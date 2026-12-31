import json
import os
from pathlib import Path
import shlex
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from click_harness import TemporaryDisplay, available

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from rerdp import cordial_compat as compat


class RevoLog(unittest.TestCase):
    def test_appends_and_rotates_in_place_past_eight_mib(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "revo.log"
            rotated = Path(root) / "revo.log.1"
            rotated.write_bytes(b"")
            with compat.revo_log(path) as f:
                f.write(b"first\n")
            self.assertEqual(path.read_bytes(), b"first\n")
            path.write_bytes(b"x" * (8 * 1024 * 1024 - 3) + b"TAIL")
            with compat.revo_log(path) as f:
                f.write(b"second\n")
            self.assertEqual(rotated.read_bytes(), b"x" * (1024 * 1024 - 4) + b"TAIL")
            self.assertEqual(path.read_bytes(), b"second\n")


class FakeRFBSocket:
    def __init__(self):
        self.incoming = bytearray(
            b"RFB 003.008\n" + b"\x01\x01" + b"\x00\x00\x00\x00"
            + struct.pack(">HH", 800, 600) + b"\x00" * 16 + struct.pack(">I", 4) + b"test")
        self.sent = []

    def settimeout(self, _timeout):
        pass

    def connect(self, _path):
        pass

    def recv(self, n):
        data = bytes(self.incoming[:n])
        del self.incoming[:n]
        return data

    def sendall(self, data):
        self.sent.append(data)

    def close(self):
        pass


class RevoStartHotkey(unittest.TestCase):
    def test_send_vnc_key_presses_and_releases_f1(self):
        fake = FakeRFBSocket()
        with patch.object(compat.socket, "socket", return_value=fake), \
                patch.dict(os.environ, {"RERDP_SOCK": "/tmp/fake-vnc.sock"}):
            self.assertTrue(compat.send_vnc_key(0xFFBE))
        self.assertIn(struct.pack(">BBHI", 4, 1, 0, 0xFFBE), fake.sent)
        self.assertIn(struct.pack(">BBHI", 4, 0, 0, 0xFFBE), fake.sent)

    def test_send_vnc_key_needs_socket_path(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(compat.send_vnc_key(0xFFBE))

    def test_press_start_hotkey_uses_f1_keysym(self):
        with patch.object(compat, "send_vnc_key", return_value=True) as send:
            self.assertTrue(compat.press_start_hotkey())
        send.assert_called_once_with(0xFFBE)

    def test_consume_auto_f1_only_once(self):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / "revo-f1").write_text("1\n")
            with patch.dict(os.environ, {"RERDP_SOCK": os.path.join(root, "vnc.sock")}):
                self.assertTrue(compat.consume_auto_f1())
                self.assertFalse(compat.consume_auto_f1())


class Compat(unittest.TestCase):
    def test_sober_launch_keeps_uri_and_uses_cordial_profile(self):
        url = "roblox://placeId=123&gameInstanceId=test"
        args, op = compat.redirect(
            ["--host", "--clear-env", "--env=DISPLAY=:100", "/usr/bin/flatpak",
             "run", compat.SOBER, url], "main")
        self.assertEqual(op, "run")
        self.assertEqual(args[-5:-1], [compat.CORDIAL, "--profile", "main", "--play"])
        self.assertEqual(args[-1], url)
        self.assertIn("--socket=x11", args)
        self.assertIn("--nosocket=wayland", args)

    def test_unknown_sober_operations_fail_closed(self):
        for args in (["--host", "flatpak", "update", compat.SOBER],
                     ["--host", "sh", "-c", f"flatpak run {compat.SOBER}; true"]):
            with self.subTest(args=args), self.assertRaises(ValueError):
                compat.redirect(args, "main")

    def test_link_restart_only_stops_the_selected_profile(self):
        with patch.object(compat, "kill_profile", return_value=0) as kill, \
                patch("rerdp.client.profile_catalog", return_value={"profiles": []}), \
                patch.object(compat.subprocess, "run") as run:
            compat.stop_cordial_for_restart("main")
        kill.assert_called_once_with("main")
        run.assert_not_called()

    def test_instance_matching_leaves_other_profiles_alone(self):
        instances = [("one", 100, compat.CORDIAL), ("two", 200, compat.CORDIAL)]
        processes = {
            100: (1, ["bwrap"]),
            101: (100, ["/app/bin/cordial-run", "--profile", "main"]),
            200: (1, ["bwrap"]),
            201: (200, ["/app/bin/cordial-run", "--profile", "other"]),
        }
        self.assertEqual(compat.matching_instances(instances, processes, "main"), ["one"])

    def test_launcher_failure_is_reported_without_waiting_out_the_timeout(self):
        dead = Mock()
        dead.poll.return_value = 1
        errors = Mock()
        errors.read.return_value = b"ReRDP could not start Cordial: profiles may not contain links\n"
        with patch.dict(os.environ, {"DISPLAY": ":0"}), \
                patch.object(compat.subprocess, "run", return_value=Mock(returncode=0)), \
                patch.object(compat.subprocess, "Popen", return_value=dead), \
                patch.object(compat.tempfile, "TemporaryFile", return_value=errors):
            with self.assertRaisesRegex(ValueError, "profiles may not contain links"):
                compat.start_cordial("main", None)

    def test_options_naming_sober_path_are_passed_through(self):
        args = ["/usr/bin/flatpak", "build-finish",
                "--filesystem=~/.var/app/org.vinegarhq.Sober/data/sober/packages:ro"]
        self.assertEqual(compat.redirect(args, "main"), (args, ""))

    def test_short_revo_link_becomes_cordial_start_link(self):
        from rerdp.cordial_launch import normalized_link
        self.assertEqual(normalized_link("roblox://placeId=1537690962&gameInstanceId=abc"),
                         "roblox://experiences/start?placeId=1537690962&gameInstanceId=abc")
        self.assertEqual(normalized_link("roblox-player://x"), "roblox-player://x")

    def test_selected_profile_roundtrip_rejects_unsafe_names(self):
        with tempfile.TemporaryDirectory() as config:
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": config}):
                compat.select_profile("main")
                self.assertEqual(compat.selected_profile(), "main")
                Path(config, "rerdp/cordial-profile").write_text("../etc\n")
                self.assertIsNone(compat.selected_profile())

    def test_dead_profile_is_not_selected(self):
        with tempfile.TemporaryDirectory() as config:
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": config}):
                self.assertIsNone(compat.selected_profile())

    def test_session_shim_command_refreshes_shortcuts(self):
        from rerdp import __main__ as main
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {"HOME": home}), \
                patch.object(compat, "ensure_user_shim"), \
                patch("rerdp.cordial_profiles.provision_shortcuts") as provision:
            with self.assertRaises(SystemExit) as result:
                main.cli(["cordial-shims"])
            self.assertEqual(result.exception.code, 0)
            provision.assert_called_once_with(home, os.getuid(), os.getgid())

    def test_host_shims_use_custom_config_and_both_roblox_schemes(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            config = home / "custom config"
            env = dict(os.environ, HOME=tmp, XDG_CONFIG_HOME=str(config))
            with patch.dict(os.environ, env), patch.object(Path, "home", return_value=home), \
                    patch.object(compat.subprocess, "check_output", return_value="PATH=/usr/bin\n"), \
                    patch.object(compat.subprocess, "run"):
                compat.select_profile("arch-profile")
                compat.ensure_user_shim()
            base = home / ".local/share/rerdp/revo-bin"
            self.assertFalse((base / "flatpak-spawn").exists())
            self.assertIn("cordial-client", (base / "flatpak").read_text())
            self.assertIn("cordial-client", (base / "xdg-open").read_text())
            self.assertTrue((config / "environment.d/995-rerdp-revo.conf").exists())
            stub = home / "record"
            stub.write_text("#!/usr/bin/env python3\nimport json,sys\nprint(json.dumps(sys.argv[1:]))\n")
            stub.chmod(0o700)
            for name in ("flatpak", "xdg-open"):
                path = base / name
                script = path.read_text()
                for command in ("rerdp", "flatpak", "xdg-open"):
                    script = script.replace("/usr/bin/" + command, shlex.quote(str(stub)))
                path.write_text(script)
            for uri in ("roblox://placeId=123&gameInstanceId=test",
                        "roblox-player://launch?ticket=example"):
                with self.subTest(uri=uri):
                    result = subprocess.check_output([str(base / "xdg-open"), uri], env=env, text=True)
                    self.assertEqual(json.loads(result), [
                        "cordial-compat", "--flatpak", "arch-profile", "run", compat.SOBER, uri])
            compat_profile = config / "rerdp" / "cordial-profile"
            compat_profile.unlink()
            for args, blocked in ((["run", compat.SOBER, "roblox://x"], True),
                                  (["run", "--command=sh", compat.SOBER + "//stable"], True),
                                  (["run", "org.example.App"], False), (["info", compat.SOBER], False)):
                with self.subTest(args=args):
                    done = subprocess.run([str(base / "flatpak"), *args], env=env, text=True, capture_output=True)
                    self.assertEqual(done.returncode, 2 if blocked else 0, done.stderr)
                    self.assertEqual("no Cordial profile" in done.stderr, blocked)
            (config / "rerdp" / "cordial-client").write_text("sober\n")
            done = subprocess.run([str(base / "flatpak"), "run", compat.SOBER], env=env, text=True, capture_output=True)
            self.assertEqual(json.loads(done.stdout), ["run", compat.SOBER])
            (config / "rerdp" / "cordial-client").unlink()
            compat_profile.write_text("arch-profile\n")
            result = subprocess.check_output([str(base / "flatpak"), "info", compat.SOBER],
                                             env=env, text=True)
            self.assertEqual(json.loads(result), [
                "cordial-compat", "--flatpak", "arch-profile", "info", compat.SOBER])

    @unittest.skipUnless(available() and compat.find_library("XRes"), "needs isolated X11 and libXRes")
    def test_active_mask_checks_xres_owner_and_restores_window_class(self):
        with TemporaryDisplay() as display, display.target() as target:
            window = str(target.window)
            target.xdotool("set_window", "--classname", "cordial", "--class", "Cordial", window)
            changed = {}
            with patch.dict(os.environ, {"DISPLAY": display.name}):
                self.assertEqual(compat.window_pid(window), str(os.getpid()))
                with patch.object(compat, "profile_process", return_value=False):
                    compat.retag_windows("other-profile", changed)
                self.assertEqual(changed, {})
                try:
                    with patch.object(compat, "profile_process", return_value=True):
                        compat.retag_windows("main", changed)
                    self.assertEqual(changed[window], (str(os.getpid()), "cordial", "Cordial"))
                    props = subprocess.check_output(["xprop", "-id", window, "WM_CLASS"], text=True)
                    self.assertIn(f'"sober", "{compat.SOBER}"', props)
                finally:
                    compat.restore_windows(changed)
                props = subprocess.check_output(["xprop", "-id", window, "WM_CLASS"], text=True)
                self.assertIn('"cordial", "Cordial"', props)


if __name__ == "__main__":
    unittest.main()
