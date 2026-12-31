import fcntl
import importlib.util
import os
from pathlib import Path
import tempfile
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from rerdp import cordial_profiles as profiles


class SharedProfiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        (self.base / "home").mkdir()
        self.owner = SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid(),
                                     pw_name="owner", pw_dir=str(self.base / "home"), pw_gecos="")
        self.actor = self.owner
        self.store = profiles.Library(self.base / "store", self.base / "views",
                                      self.owner, self.actor, "Desktop",
                                      home_lookup=lambda uid: str(self.base / "home"))
        self.store.normalize = lambda path, uid, gid: None
        self.mounts = []
        self.store.mount = lambda src, dst: self.mounts.append((src, dst))
        self.store.unmount = lambda dst: self.mounts.append(("unmount", dst))

    def test_create_label_and_catalog(self):
        self.store.create("main", "mikikraw")
        self.assertEqual(self.store.catalog()["profiles"][0]["title"], "main - mikikraw")
        self.store.label("main", "Mikikrawalt")
        self.assertEqual(self.store.catalog()["profiles"][0]["username"], "Mikikrawalt")
        with self.assertRaises(profiles.ProfileError):
            self.store.create("main", "")

    def test_delete_removes_profile_and_catalog_entry(self):
        self.store.create("main", "mikikraw")
        self.store.delete("main")
        self.assertEqual(self.store.catalog()["profiles"], [])
        self.assertFalse(self.store.profile_path("main").exists())
        with self.assertRaises(profiles.ProfileError):
            self.store.delete("main")

    def test_fps_mode_defaults_writes_custom_values_and_rejects_invalid(self):
        home = str(self.base / "home")
        self.assertEqual(profiles.fps_mode(home), "default")
        profiles.write_fps(home, os.getuid(), os.getgid(), "60")
        self.assertEqual(profiles.fps_mode(home), "60")
        profiles.write_fps(home, os.getuid(), os.getgid(), "59")
        self.assertEqual(profiles.fps_mode(home), "59")
        profiles.write_fps(home, os.getuid(), os.getgid(), 137)
        self.assertEqual(profiles.fps_mode(home), "137")
        for bad in ("0", "1001", "abc", "-5"):
            with self.assertRaises(profiles.ProfileError):
                profiles.write_fps(home, os.getuid(), os.getgid(), bad)
        self.assertEqual(profiles.fps_mode(home), "137")

    def test_invalid_catalog_is_not_overwritten(self):
        self.store.base.mkdir(parents=True)
        for index, content in enumerate(("", "{", "[]", '{"profiles": []}')):
            with self.subTest(content=content):
                self.store.catalog_path.write_text(content)
                name = f"new{index}"
                with self.assertRaisesRegex(profiles.ProfileError, "catalog"):
                    self.store.create(name, "")
                self.assertEqual(self.store.catalog_path.read_text(), content)
                self.assertFalse(self.store.profile_path(name).exists())

    def test_unreadable_catalog_blocks_creation(self):
        with patch.object(Path, "read_text", side_effect=PermissionError("denied")):
            with self.assertRaisesRegex(profiles.ProfileError, "catalog"):
                self.store.create("main", "")
        self.assertFalse(self.store.profile_path("main").exists())

    def test_process_identity_is_stable_across_scheduler_states(self):
        for state in ("R", "S", "D", "T"):
            stat = f"{os.getpid()} (cordial (launcher)) {state} " + "0 " * 18 + "12345"
            with self.subTest(state=state), patch.object(Path, "read_bytes", return_value=stat.encode()):
                self.assertEqual(profiles.process_identity(os.getpid()), "12345")

    def test_exited_process_cannot_hold_a_claim(self):
        for state in ("Z", "X"):
            stat = f"{os.getpid()} (cordial-launch) {state} " + "0 " * 18 + "12345"
            with self.subTest(state=state), patch.object(Path, "read_bytes", return_value=stat.encode()):
                self.assertIsNone(profiles.process_identity(os.getpid()))

    def test_legacy_claim_stays_live_after_scheduler_state_changes(self):
        claim = {"supervisor": os.getpid(), "identity": "12345:S", "uid": os.getuid()}
        stat = f"{os.getpid()} (cordial-launch) R " + "0 " * 18 + "12345"
        with patch.object(Path, "read_bytes", return_value=stat.encode()):
            self.assertTrue(self.store._claim_live(claim))

    def test_reused_pid_does_not_keep_a_claim_live(self):
        claim = {"supervisor": os.getpid(), "identity": "12345:S", "uid": os.getuid()}
        with patch.object(profiles, "process_identity", return_value="67890"):
            self.assertFalse(self.store._claim_live(claim))

    def test_unsafe_names_and_labels(self):
        for name in ("", ".", "../main", "/main", "a/b", "main\n", "-x", "x" * 65):
            with self.subTest(name=name), self.assertRaises(profiles.ProfileError):
                self.store.create(name, "")
        for label in ("a\nb", "a\x00b", "x" * 33):
            with self.subTest(label=label), self.assertRaises(profiles.ProfileError):
                self.store.create("safe", label)

    def test_claim_is_exclusive_and_release_does_not_delete_data(self):
        self.store.create("main", "")
        path = self.store.profile_path("main")
        (path / "account.db").write_bytes(b"keep")
        with patch.object(profiles, "process_identity", return_value="start"):
            result = self.store.claim("main", os.getpid())
            self.assertEqual(result["profile"], "main")
            self.assertEqual(self.mounts[0][0], path)
            self.assertEqual(self.mounts[0][1], Path(self.owner.pw_dir) /
                             ".var/app/io.github.luohoa97.Cordial/data/cordial/profiles/main")
            with self.assertRaises(profiles.ProfileError):
                self.store.claim("main", os.getpid() + 1)
            with patch.object(profiles, "is_mount", return_value=True):
                self.store.release("main", result["token"])
        self.assertEqual((path / "account.db").read_bytes(), b"keep")
        self.assertEqual(self.mounts[-1][0], "unmount")
        self.assertFalse(self.store.catalog()["profiles"][0]["busy"])

    def test_active_cordial_lock_blocks_release(self):
        self.store.create("main", "")
        with patch.object(profiles, "process_identity", return_value="start"):
            result = self.store.claim("main", os.getpid())
            target = Path(self.mounts[0][1])
            with open(target / ".lock", "a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with patch.object(profiles, "is_mount", return_value=True):
                    with self.assertRaises(profiles.ProfileError):
                        self.store.release("main", result["token"])

    def test_release_preserves_data_under_the_mountpoint(self):
        self.store.create("main", "")
        with patch.object(profiles, "process_identity", return_value="start"):
            result = self.store.claim("main", os.getpid())
        target = Path(result["target"])
        # A bind mount hides this account-local data until it is unmounted.
        (target / "account.db").write_bytes(b"local login")
        with patch.object(profiles, "is_mount", return_value=True):
            self.store.release("main", result["token"])
        self.assertTrue((target / "account.db").exists())
        self.assertEqual((target / "account.db").read_bytes(), b"local login")
        self.assertFalse(self.store.catalog()["profiles"][0]["busy"])
        with self.assertRaisesRegex(profiles.ProfileError, "refusing to replace"):
            self.store.target("main", self.owner.pw_uid)

    def test_claim_quarantines_a_stale_nonempty_view(self):
        self.store.create("main", "")
        home = Path(self.owner.pw_dir)
        target = home / ".var/app/io.github.luohoa97.Cordial/data/cordial/profiles/main"
        target.mkdir(parents=True)
        (target / "keep").write_text("login")
        with patch.object(profiles, "process_identity", return_value="start"):
            result = self.store.claim("main", os.getpid())
        self.assertEqual(Path(result["target"]), target)
        self.assertEqual(self.mounts[0][1], target)
        aside = [p for p in target.parent.iterdir() if p.name.startswith("main.local-")]
        self.assertEqual(len(aside), 1)
        self.assertEqual((aside[0] / "keep").read_text(), "login")
        self.assertFalse(any(target.iterdir()))

    def test_mounted_view_is_never_quarantined(self):
        self.store.create("main", "")
        target = self.store.target("main", self.owner.pw_uid)
        (target / "keep").write_text("login")
        with patch.object(profiles, "is_mount", return_value=True):
            with self.assertRaisesRegex(profiles.ProfileError, "already mounted"):
                self.store._quarantine_view("main", self.owner.pw_uid)
        self.assertEqual((target / "keep").read_text(), "login")

    def test_stale_cleanup_preserves_data_under_the_mountpoint(self):
        self.store.create("main", "")
        target = self.store.target("main", self.owner.pw_uid)
        (target / "account.db").write_bytes(b"local login")
        answers = [True]
        with patch.object(profiles, "is_mount",
                          side_effect=lambda _p: answers.pop(0) if answers else False):
            self.store._settle_stale("main", {"uid": self.owner.pw_uid})
        self.assertEqual(self.mounts, [("unmount", target)])
        aside = [p for p in target.parent.iterdir() if p.name.startswith("main.local-")]
        self.assertEqual(len(aside), 1)
        self.assertEqual((aside[0] / "account.db").read_bytes(), b"local login")
        self.assertFalse(any(target.iterdir()))

    def test_active_cordial_lock_blocks_stale_cleanup(self):
        self.store.create("main", "")
        target = self.store.target("main", self.owner.pw_uid)
        with open(target / ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with patch.object(profiles, "is_mount", return_value=True):
                with self.assertRaisesRegex(profiles.ProfileError, "still running"):
                    self.store._settle_stale("main", {"uid": self.owner.pw_uid})
        self.assertEqual(self.mounts, [])

    def test_claim_survives_a_deleted_session_account(self):
        self.store.create("main", "")
        self.store.home_lookup = Mock(side_effect=KeyError("uid not found"))
        self.store._settle_stale("main", {"uid": 4242})
        self.assertEqual(self.mounts, [])

    def test_same_filesystem_bind_mounts_release_and_reopen(self):
        script = """
import os, subprocess, sys, types
from pathlib import Path
from rerdp import cordial_profiles as P
base = Path(sys.argv[1]); home = base / "my home"; home.mkdir()
me = types.SimpleNamespace(pw_uid=0, pw_gid=0, pw_name="t", pw_dir=str(home))
lib = P.Library(base / "s", base / "v", me, me, "sess"); lib.create("main")
for release in (True, False, True):
    child = subprocess.Popen(["sleep", "30"])
    claim = lib.claim("main", child.pid)
    assert P.mounts_under(home) == [claim["target"]], P.mounts_under(home)
    Path(claim["target"], "login").write_text("keep")
    child.kill(); child.wait()
    if release:
        lib.release("main", claim["token"])
        assert not P.mounts_under(home)
assert (lib.profile_path("main") / "login").read_text() == "keep"
# A mount left by an older version, whose claim another session has since replaced.
orphan = lib._target("main", 0, create=True)
lib.mount(lib.profile_path("main"), orphan)
child = subprocess.Popen(["sleep", "30"])
claim = lib.claim("main", child.pid)
assert P.mounts_under(home) == [claim["target"]], P.mounts_under(home)
child.kill(); child.wait()
lib.release("main", claim["token"])
assert (lib.profile_path("main") / "login").read_text() == "keep"
"""
        prefix = ["unshare", "-rm"]
        if subprocess.run([*prefix, "true"], capture_output=True).returncode:
            self.skipTest("needs unprivileged user namespaces")
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, PYTHONPATH=str(Path(profiles.__file__).parents[1]))
            result = subprocess.run([*prefix, sys.executable, "-B", "-c", script, tmp],
                                    env=env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_wrong_release_token_is_rejected(self):
        self.store.create("main", "")
        with patch.object(profiles, "process_identity", return_value="start"):
            self.store.claim("main", os.getpid())
            with self.assertRaises(profiles.ProfileError):
                self.store.release("main", "wrong")

    def test_symlink_and_hardlink_profile_contents_are_left_alone(self):
        original = profiles.Library.normalize
        self.store.create("main", "")
        path = self.store.profile_path("main")
        outside = self.base / "outside"
        outside.write_text("unchanged")
        (path / "link").symlink_to(outside)
        os.link(outside, path / "hardlink")
        os.mkfifo(path / "pipe")
        original(self.store, path, os.getuid(), os.getgid())
        self.assertTrue((path / "link").is_symlink())
        self.assertEqual(outside.read_text(), "unchanged")
        self.assertEqual((path / "hardlink").read_text(), "unchanged")
        self.assertTrue((path / "pipe").exists())
        # Claiming must still work; the old guard made such a profile unusable.
        with patch.object(profiles, "process_identity", return_value="start"):
            self.store.claim("main", os.getpid())
        self.assertTrue((path / "link").is_symlink())

    def test_normalize_rejects_replaced_profile_root(self):
        self.store.create("main", "")
        path = self.store.profile_path("main")
        path.rmdir()
        path.symlink_to(self.base / "outside", target_is_directory=True)
        with self.assertRaises((profiles.ProfileError, OSError)):
            profiles.Library.normalize(self.store, path, os.getuid(), os.getgid())

    def test_managed_identity_is_resolved_from_registry_not_owner_argument(self):
        owner = SimpleNamespace(pw_uid=1000, pw_name="owner", pw_gecos="")
        actor = SimpleNamespace(pw_uid=1200, pw_name="rdp1", pw_gecos="ReRdp-managed")
        entry = {"username": "rdp1", "uid": 1200, "owner": 1000, "name": "First"}
        owned_entry = {"username": "rdp2", "uid": 1201, "owner": 1000, "name": "Second"}
        stranger = SimpleNamespace(pw_uid=1300, pw_name="stranger", pw_gecos="")
        people = {1000: owner, 1200: actor, 1300: stranger}
        with patch.object(profiles.pwd, "getpwuid", side_effect=lambda uid: people[uid]):
            self.assertEqual(profiles.identities(1200, [entry]), (owner, actor, "First"))
            self.assertEqual(profiles.identities(1000, [entry, owned_entry]), (owner, owner, None))
            with self.assertRaises(profiles.ProfileError):
                profiles.identities(1200, [])
            with self.assertRaises(profiles.ProfileError):
                profiles.identities(1300, [entry])

    def test_import_copies_data_once_and_leaves_source_untouched(self):
        source = self.base / "source"
        (source / "main/data/files").mkdir(parents=True)
        (source / "main/data/files/login.db").write_bytes(b"login")
        (source / "main/runtime").mkdir()
        (source / "main/runtime/socket").write_text("ephemeral")
        (source / "bad/data").mkdir(parents=True)
        (source / "bad/data/link").symlink_to("/etc/passwd")
        (source / "broken").mkdir()
        imported = self.store.import_flatpak(source)
        self.assertEqual(imported, ["main"])
        copied = self.store.profile_path("main") / "data/files/login.db"
        self.assertEqual(copied.read_bytes(), b"login")
        self.assertFalse((self.store.profile_path("main") / "runtime").exists())
        self.assertEqual((source / "main/data/files/login.db").read_bytes(), b"login")
        self.assertEqual(self.store.import_flatpak(source), [])

    def test_claim_sets_an_existing_account_profile_aside(self):
        self.store.create("main", "")
        home = Path(self.owner.pw_dir)
        existing = home / ".var/app/io.github.luohoa97.Cordial/data/cordial/profiles/main"
        existing.mkdir(parents=True)
        (existing / "keep").write_text("login")
        with patch.object(profiles, "process_identity", return_value="start"):
            result = self.store.claim("main", os.getpid())
        self.assertEqual(Path(result["target"]), existing)
        aside = [p for p in existing.parent.iterdir() if p.name.startswith("main.local-")]
        self.assertEqual(len(aside), 1)
        self.assertEqual((aside[0] / "keep").read_text(), "login")
        self.assertEqual(self.mounts[0][1], existing)

    def test_client_mode_defaults_and_validates(self):
        home = self.base / "home"
        self.assertEqual(profiles.client_mode(str(home)), "cordial")
        profiles.write_client_mode(str(home), os.getuid(), os.getgid(), "sober")
        self.assertEqual(profiles.client_mode(str(home)), "sober")
        with self.assertRaises(profiles.ProfileError):
            profiles.write_client_mode(str(home), os.getuid(), os.getgid(), "bogus")

    def test_render_mode_defaults_and_validates(self):
        home = self.base / "home"
        self.assertEqual(profiles.render_mode(str(home)), "auto")
        profiles.write_render_mode(str(home), os.getuid(), os.getgid(), "software")
        self.assertEqual(profiles.render_mode(str(home)), "software")
        with self.assertRaises(profiles.ProfileError):
            profiles.write_render_mode(str(home), os.getuid(), os.getgid(), "bogus")
        (home / ".config/rerdp/cordial-render").write_text("nonsense\n")
        self.assertEqual(profiles.render_mode(str(home)), "auto")

    def test_selection_and_shortcut_provisioning_for_an_existing_session(self):
        home = self.base / "home"
        profiles.write_selection(str(home), os.getuid(), os.getgid(), "main")
        self.assertEqual(profiles.read_selection(str(home)), "main")
        profiles.provision_shortcuts(str(home), os.getuid(), os.getgid())
        for relative in (".local/share/applications/rerdp-cordial.desktop",
                         ".local/share/applications/rerdp-revo.desktop",
                         "Desktop/rerdp-cordial.desktop", "Desktop/rerdp-revo.desktop"):
            path = home / relative
            self.assertTrue(path.is_file(), relative)
            self.assertIn("Exec=/usr/bin/rerdp", path.read_text())
            self.assertEqual(path.stat().st_mode & 0o777, 0o755)
        for name in ("org.vinegarhq.Sober.desktop", "io.github.luohoa97.Cordial.desktop",
                     "com.revolutionmacro.RevolutionMacro.desktop"):
            hidden = home / ".local/share/applications" / name
            self.assertIn("NoDisplay=true", hidden.read_text(), name)
            self.assertIn("Hidden=true", hidden.read_text(), name)
            self.assertFalse((home / "Desktop" / name).exists(), name)

    def test_existing_stock_desktop_launchers_are_hidden_without_deleting_them(self):
        home = self.base / "home"
        desktop = home / "Desktop"
        desktop.mkdir()
        stock = desktop / "io.github.luohoa97.Cordial.desktop"
        stock.write_text("[Desktop Entry]\nName=Cordial\nExec=flatpak run io.github.luohoa97.Cordial\n")
        original = stock.read_bytes()
        custom = desktop / "my-launcher.desktop"
        custom.write_text("custom")
        profiles.provision_shortcuts(str(home), os.getuid(), os.getgid())
        self.assertFalse(stock.exists())
        self.assertEqual((desktop / ("." + stock.name)).read_bytes(), original)
        self.assertEqual(custom.read_text(), "custom")

    def test_existing_hidden_desktop_backup_is_not_overwritten(self):
        home = self.base / "home"
        desktop = home / "Desktop"
        desktop.mkdir()
        name = "org.vinegarhq.Sober.desktop"
        (desktop / name).write_text("stock")
        (desktop / ("." + name)).write_text("previous backup")
        profiles.provision_shortcuts(str(home), os.getuid(), os.getgid())
        self.assertEqual((desktop / name).read_text(), "stock")
        self.assertEqual((desktop / ("." + name)).read_text(), "previous backup")

    @unittest.skipUnless(importlib.util.find_spec("gi"), "needs Gio desktop database")
    def test_stock_entry_is_masked_in_the_desktop_database(self):
        home = self.base / "home"
        exported = self.base / "export"
        (exported / "applications").mkdir(parents=True)
        name = "io.github.luohoa97.Cordial.desktop"
        (exported / "applications" / name).write_text(
            "[Desktop Entry]\nType=Application\nName=Cordial\nExec=/usr/bin/true\n")
        env = dict(os.environ, HOME=str(home), XDG_DATA_HOME=str(home / ".local/share"),
                   XDG_DATA_DIRS=str(exported))
        code = ("from gi.repository import Gio; import sys; "
                "print('visible' if any(app.get_id() == sys.argv[1] "
                "for app in Gio.AppInfo.get_all()) else 'hidden')")
        self.assertEqual(subprocess.check_output([sys.executable, "-c", code, name],
                                                env=env, text=True).strip(), "visible")
        profiles.provision_shortcuts(str(home), os.getuid(), os.getgid())
        self.assertEqual(subprocess.check_output([sys.executable, "-c", code, name],
                                                env=env, text=True).strip(), "hidden")

    def test_target_rejects_symlinked_home_component(self):
        self.store.create("main", "")
        home = Path(self.owner.pw_dir)
        (home / ".var").symlink_to(self.base / "elsewhere")
        with self.assertRaises(profiles.ProfileError):
            self.store.target("main", self.owner.pw_uid)

    def test_disappearing_lock_file_is_not_an_internal_error(self):
        target = self.base / "view"
        target.mkdir()
        lock_path = target / ".lock"
        lock_path.write_text("")
        original_lstat = os.lstat
        original_open = os.open

        def racing_open(path, *args, **kwargs):
            if str(path) == str(lock_path):
                raise FileNotFoundError(path)
            return original_open(path, *args, **kwargs)

        with patch.object(profiles.os, "open", side_effect=racing_open):
            self.assertFalse(profiles.Library._account_lock_held(target))

    def test_normalize_survives_a_file_vanishing_during_walk(self):
        original = profiles.Library.normalize
        self.store.create("main", "")
        path = self.store.profile_path("main")
        (path / "gone.bin").write_text("x")
        original_lstat = os.lstat

        def racing_lstat(name, *args, **kwargs):
            if str(name).endswith("gone.bin"):
                raise FileNotFoundError(name)
            return original_lstat(name, *args, **kwargs)

        with patch.object(profiles.os, "lstat", side_effect=racing_lstat):
            original(self.store, path, os.getuid(), os.getgid())
        self.assertTrue(path.is_dir())

    def test_failed_mount_does_not_leave_busy_lease(self):
        self.store.create("main", "")
        self.store.mount = Mock(side_effect=OSError("mount refused"))
        with patch.object(profiles, "process_identity", return_value="start"):
            with self.assertRaises(OSError):
                self.store.claim("main", os.getpid())
        self.assertFalse(self.store.catalog()["profiles"][0]["busy"])


class SymlinkSafety(unittest.TestCase):
    """Finding #1 / N3: the root-run session writers must never follow a symlink
    planted in the account's home. Content is written as the current user here, but
    the follow/no-follow behaviour is identical to the root path in production."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.home = self.base / "home"
        (self.home / ".config").mkdir(parents=True)
        self.cfg = self.home / ".config" / "rerdp"
        self.victim = self.base / "victim"
        self.victim.write_text("ORIGINAL\n")
        self.uid, self.gid = os.getuid(), os.getgid()

    def test_symlink_at_each_leaf_is_replaced_not_followed(self):
        cases = [
            ("cordial-client", lambda: profiles.write_client_mode(str(self.home), self.uid, self.gid, "sober"), "sober\n"),
            ("cordial-render", lambda: profiles.write_render_mode(str(self.home), self.uid, self.gid, "software"), "software\n"),
            ("cordial-profile", lambda: profiles.write_selection(str(self.home), self.uid, self.gid, "main"), "main\n"),
            ("cordial-fps", lambda: profiles.write_fps(str(self.home), self.uid, self.gid, "120"), "120\n"),
        ]
        for leaf, writer, expected in cases:
            with self.subTest(leaf=leaf):
                self.cfg.mkdir(parents=True, exist_ok=True)
                link = self.cfg / leaf
                if link.is_symlink() or link.exists():
                    link.unlink()
                self.victim.write_text("ORIGINAL\n")
                os.symlink(self.victim, link)
                writer()
                self.assertEqual(self.victim.read_text(), "ORIGINAL\n")   # never followed
                self.assertFalse((self.cfg / leaf).is_symlink())          # replaced in place
                self.assertEqual((self.cfg / leaf).read_text(), expected)

    def test_symlinked_parent_directory_is_refused(self):
        outside = self.base / "outside"
        outside.mkdir()
        os.symlink(outside, self.cfg)                 # ~/.config/rerdp is a symlink to elsewhere
        with self.assertRaises(profiles.ProfileError):
            profiles.write_client_mode(str(self.home), self.uid, self.gid, "sober")
        self.assertFalse((outside / "cordial-client").exists())

    def test_dangling_symlink_leaf_is_replaced(self):
        self.cfg.mkdir(parents=True)
        os.symlink(self.base / "nonexistent", self.cfg / "cordial-client")
        profiles.write_client_mode(str(self.home), self.uid, self.gid, "sober")
        self.assertEqual((self.cfg / "cordial-client").read_text(), "sober\n")
        self.assertFalse((self.base / "nonexistent").exists())

    def test_missing_home_raises_profileerror(self):
        # A bad home must give a clean ProfileError (matching the old _home_dirs), not a
        # raw OSError that helper.main would report as "internal error".
        with self.assertRaises(profiles.ProfileError):
            profiles.write_client_mode(str(self.base / "nonexistent-home"), self.uid, self.gid, "sober")

    def test_symlinked_home_raises_profileerror(self):
        real = self.base / "realhome"
        real.mkdir()
        link = self.base / "linkhome"
        os.symlink(real, link)
        with self.assertRaises(profiles.ProfileError):
            profiles.write_client_mode(str(link), self.uid, self.gid, "sober")

    def test_preexisting_temp_file_does_not_block_the_write(self):
        self.cfg.mkdir(parents=True)
        (self.cfg / ".cordial-client.00000000deadbeef.new").write_text("stale")
        profiles.write_client_mode(str(self.home), self.uid, self.gid, "sober")
        self.assertEqual((self.cfg / "cordial-client").read_text(), "sober\n")

    def test_provision_leaves_a_symlinked_launcher_untouched(self):
        apps = self.home / ".local" / "share" / "applications"
        apps.mkdir(parents=True)
        os.symlink(self.victim, apps / "rerdp-cordial.desktop")
        profiles.provision_shortcuts(str(self.home), self.uid, self.gid)
        self.assertEqual(self.victim.read_text(), "ORIGINAL\n")
        self.assertTrue((apps / "rerdp-cordial.desktop").is_symlink())


if __name__ == "__main__":
    unittest.main()


if __name__ == "__main__":
    unittest.main()
