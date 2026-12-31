"""Unit tests: no root, no system changes.  python3 -m unittest discover tests"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, mock_open, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from rerdp import validate as V
from rerdp.registry import Registry, listening, probe


class Validation(unittest.TestCase):
    def test_session_names(self):
        for ok in ["Macro 1", "a", "Test-1.x", "x" * 32]:
            self.assertEqual(V.session_name(ok), ok)
        for bad in ["", " x", "x ", "a;b", "$(id)", "`id`", "a\nb", "macro1\n", "x" * 33, "../x", "a|b", "a'b", 'a"b', "a&b", None]:
            with self.assertRaises(V.ValidationError, msg=repr(bad)):
                V.session_name(bad)

    def test_usernames(self):
        for ok in ["macro1", "ab", "rerdp-1", "test_user"]:
            self.assertEqual(V.username(ok), ok)
        for bad in ["Macro", "1abc", "a", "root", "gdm", "../etc", "a b", "a;b", "-rf", "user\n", "x" * 32, "", None]:
            with self.assertRaises(V.ValidationError, msg=repr(bad)):
                V.username(bad)

    def test_password(self):
        V.password("longenough1")
        for bad in ["short", "a" * 129, "good\npassword", "good\rpass1", "nul\0password", None]:
            with self.assertRaises(V.ValidationError, msg=repr(bad)):
                V.password(bad)

    def test_short_passwords_only_when_allowed(self):
        V.password("ab", allow_short=True)
        V.password("a", allow_short=True)
        for bad in ["", "a\nb", "x" * 129]:
            with self.assertRaises(V.ValidationError, msg=repr(bad)):
                V.password(bad, allow_short=True)
        with self.assertRaises(V.ValidationError):
            V.password("ab")

    def test_geometry_and_desktop(self):
        self.assertEqual(V.geometry("1280x800"), "1280x800")
        for bad in ["1280", "100x100", "9000x800", "1280x800\n", "1280 x 800", "axb"]:
            with self.assertRaises(V.ValidationError, msg=repr(bad)):
                V.geometry(bad)
        for ok in V.DESKTOPS:
            V.desktop(ok)
        with self.assertRaises(V.ValidationError):
            V.desktop("gnome")


class RegistryTest(unittest.TestCase):
    def test_roundtrip_and_missing(self):
        with tempfile.TemporaryDirectory() as d:
            r = Registry(d)
            self.assertEqual(r.load(), [])
            with r.locked():
                r.save([{"username": "a1", "name": "A"}])
            self.assertEqual(r.load(), [{"username": "a1", "name": "A"}])
            self.assertEqual(oct(os.stat(r.path).st_mode & 0o777), "0o644")


class Gpu(unittest.TestCase):
    def test_render_nodes_without_devices(self):
        from rerdp import client
        with patch("glob.glob", return_value=[]):
            self.assertEqual(client.render_nodes(), [])

    def test_render_nodes_labels_and_missing_driver(self):
        from rerdp import client
        with patch("glob.glob", return_value=["/dev/dri/renderD129", "/dev/dri/renderD128"]), \
             patch.object(os, "readlink", side_effect=["../../drivers/i915", OSError("missing")]):
            self.assertEqual(client.render_nodes(), [
                ("/dev/dri/renderD128", "renderD128 (i915)"),
                ("/dev/dri/renderD129", "renderD129 (unknown driver)")])

    def test_gpu_values(self):
        for ok in ("off", "auto", "/dev/dri/renderD128", "/dev/dri/renderD9"):
            self.assertEqual(V.gpu(ok), ok)
        for bad in ("", "x; reboot", "/dev/dri/../../etc/passwd", "/dev/dri/renderD1234", "/dev/dri/card0", "OFF", None, "off\n"):
            with self.assertRaises(V.ValidationError, msg=repr(bad)):
                V.gpu(bad)

    def test_new_sessions_default_to_automatic(self):
        from rerdp import client, settings
        with patch.object(settings, "load", return_value={}):
            self.assertEqual(client.gpu_mode("x1"), "auto")
        with patch.object(settings, "load", return_value={"gpu": {"x1": "off"}}):
            self.assertEqual(client.gpu_mode("x1"), "off")


class Probe(unittest.TestCase):
    def test_probe_reads_listener_state_without_opening_a_socket(self):
        path = "/run/rerdp/x1/vnc.sock"
        live = "Num RefCount Protocol Flags Type St Inode Path\n0000: 00000002 00000000 00010000 0001 01 12345 " + path + "\n"
        stale = "Num RefCount Protocol Flags Type St Inode Path\n0000: 00000002 00000000 00000000 0001 01 12345 " + path + "\n"
        with patch("builtins.open", mock_open(read_data=live)):
            self.assertTrue(probe(path))
        with patch("builtins.open", mock_open(read_data=stale)):
            self.assertFalse(probe(path))
        with patch("builtins.open", mock_open(read_data="Num RefCount Protocol Flags Type St Inode Path\n")):
            self.assertFalse(probe(path + ".missing"))

    def test_listening_returns_every_listener_in_one_pass(self):
        rows = ["Num RefCount Protocol Flags Type St Inode Path",
                "0000: 00000002 00000000 00010000 0001 01 1 /run/rerdp/a/vnc.sock",
                "0000: 00000002 00000000 00010000 0001 01 2 /run/rerdp/b/vnc.sock",
                "0000: 00000002 00000000 00000000 0001 01 3 /run/rerdp/c/vnc.sock",
                "0000: 00000002 00000000 00010000 0001 03 4 /run/rerdp/d/vnc.sock",
                "0000: 00000002 00000000 00000000 0001 03 5"]
        with patch("builtins.open", mock_open(read_data="\n".join(rows) + "\n")) as m:
            self.assertEqual(listening(), {"/run/rerdp/a/vnc.sock", "/run/rerdp/b/vnc.sock"})
        m.assert_called_once()


class SessionUsage(unittest.TestCase):
    def test_per_session_cpu_ignores_new_and_exited_process_totals(self):
        from rerdp.client import calculate_session_usage
        sessions = [{"username": "rerdp1", "uid": 1201, "running": True}]
        previous = {"time": 10, "cpu": {(11, 100): 100, (12, 100): 9000},
                    "uid_cpu": {1201: 9100}}
        processes = [
            {"pid": 11, "uid": 1201, "comm": "Xvnc", "starttime": 100,
             "cpu_ticks": 150, "rss_pages": 10},
            {"pid": 13, "uid": 1201, "comm": "app", "starttime": 1100,
             "cpu_ticks": 50000, "rss_pages": 20},
        ]
        usage, _ = calculate_session_usage(sessions, processes, previous, now=12,
                                           clock_ticks=100, page_size=4096, cpu_count=2)
        self.assertAlmostEqual(usage["per_session"]["rerdp1"]["cpu_percent"], 12.5)
        self.assertEqual(usage["per_session"]["rerdp1"]["memory_bytes"], 30 * 4096)

    def test_combines_cpu_memory_and_runtime_across_managed_sessions(self):
        from rerdp.client import calculate_session_usage
        sessions = [
            {"username": "rerdp1", "uid": 1201, "running": True},
            {"username": "rerdp2", "uid": 1202, "running": True},
        ]
        previous = {"time": 10.0, "cpu": {(11, 100): 100, (22, 200): 200}}
        processes = [
            {"pid": 11, "uid": 1201, "comm": "Xvnc", "starttime": 100, "cpu_ticks": 150, "rss_pages": 200},
            {"pid": 12, "uid": 1201, "comm": "mate-session", "starttime": 300, "cpu_ticks": 80, "rss_pages": 100},
            {"pid": 22, "uid": 1202, "comm": "Xvnc", "starttime": 200, "cpu_ticks": 240, "rss_pages": 80},
            {"pid": 99, "uid": 9999, "comm": "unrelated", "starttime": 300, "cpu_ticks": 1000, "rss_pages": 9000},
        ]
        usage, sample = calculate_session_usage(
            sessions, processes, previous=previous, now=12.0,
            clock_ticks=100, page_size=4096, cpu_count=2)
        self.assertAlmostEqual(usage["cpu_percent"], 22.5)
        self.assertEqual(usage["memory_bytes"], 380 * 4096)
        self.assertEqual(usage["runtime_seconds"], {"rerdp1": 11.0, "rerdp2": 10.0})
        self.assertEqual(sample["cpu"], {(11, 100): 150, (12, 300): 80, (22, 200): 240})

    def test_memory_counts_private_pages_so_shared_libraries_are_not_added_per_process(self):
        from rerdp.client import calculate_session_usage
        sessions = [{"username": "rerdp1", "uid": 1201, "running": True}]
        processes = [{"pid": 100 + i, "uid": 1201, "comm": "app", "starttime": 1, "cpu_ticks": 0,
                      "rss_pages": 12000, "shared_pages": 11500} for i in range(50)]
        usage, _ = calculate_session_usage(sessions, processes, now=1.0, clock_ticks=100, page_size=4096, cpu_count=1)
        self.assertEqual(usage["memory_bytes"], 50 * 500 * 4096)
        odd = [{"pid": 1, "uid": 1201, "comm": "x", "starttime": 1, "cpu_ticks": 0, "rss_pages": 10, "shared_pages": 50}]
        usage, _ = calculate_session_usage(sessions, odd, now=1.0, clock_ticks=100, page_size=4096, cpu_count=1)
        self.assertEqual(usage["memory_bytes"], 0)

    def test_usage_format_is_compact_and_handles_first_cpu_sample(self):
        from rerdp.client import calculate_session_usage, format_runtime, format_session_usage
        usage, _ = calculate_session_usage(
            [{"username": "rerdp1", "uid": 1201, "running": True}],
            [{"pid": 11, "uid": 1201, "comm": "Xvnc", "starttime": 100, "cpu_ticks": 150, "rss_pages": 256}],
            now=12.0, clock_ticks=100, page_size=4096, cpu_count=1,
            gpu={"gpu_percent": 40, "per_pid": {11: {"gpu_percent": 25, "vram_bytes": 1024 ** 3}}})
        self.assertEqual(usage["per_session"]["rerdp1"]["gpu_percent"], 25)
        self.assertEqual(usage["per_session"]["rerdp1"]["vram_bytes"], 1024 ** 3)
        self.assertIsNone(usage["cpu_percent"])
        self.assertEqual(format_runtime(3661), "1:01:01")
        self.assertEqual(format_session_usage(usage), "All sessions · CPU - · RAM 1.0 MB")
        usage["gpu"] = {"gpu_percent": 25, "vram_used": 1024 ** 3, "vram_total": 4 * 1024 ** 3}
        self.assertEqual(format_session_usage(usage),
                         "All sessions · CPU - · RAM 1.0 MB · GPU 25% · VRAM 1.0 GB / 4.0 GB")

    def test_gpu_usage_reads_sysfs_and_nvidia_smi(self):
        from rerdp import client
        with tempfile.TemporaryDirectory() as tmp:
            card = pathlib.Path(tmp) / "card1" / "device"
            card.mkdir(parents=True)
            (card / "gpu_busy_percent").write_text("40\n")
            (card / "mem_info_vram_used").write_text(str(512 * 1024 ** 2) + "\n")
            (card / "mem_info_vram_total").write_text(str(1024 ** 3) + "\n")
            smi = types.SimpleNamespace(stdout="20, 1024, 4096\n", returncode=0)
            with patch.object(client.glob, "glob", return_value=[str(card)]), \
                    patch.object(client.shutil, "which", return_value="/usr/bin/nvidia-smi"), \
                    patch.object(client.subprocess, "run", return_value=smi):
                gpu = client.gpu_usage(force=True)
        self.assertEqual(gpu["gpu_percent"], 40)
        self.assertEqual(gpu["vram_used"], 512 * 1024 ** 2 + 1024 ** 3)
        self.assertEqual(gpu["vram_total"], 1024 ** 3 + 4 * 1024 ** 3)


class StartupDefaults(unittest.TestCase):
    def test_cordial_launcher_selects_raw_camera_and_preserves_other_settings(self):
        from rerdp import client, helper
        from rerdp.cordial_launch import configure_pointer_acceleration
        import shlex
        cfg = client.autostart_config("x1")
        command = cfg["cordial"]["command"]
        self.assertEqual(command, "/usr/bin/rerdp cordial --no-ui")
        apps = helper._clean_apps(json.dumps({"apps": [{"id": "cordial", "command": command, "delay": 3}]}))
        line = f"( sleep 3; {apps[0]['command']} ) >> /dev/null 2>&1 &\n"
        self.assertEqual(subprocess.run(["sh", "-n"], input=line, text=True).returncode, 0)
        with tempfile.TemporaryDirectory() as d:
            home = os.path.join(d, "home")
            config = os.path.join(home, ".config", "cordial", "shell.json")
            os.makedirs(os.path.dirname(config))
            with open(config, "w") as f:
                json.dump({"appearance": "dark", "pointer_acceleration": "always", "close_on_leave": False}, f)
            configure_pointer_acceleration(config)
            with open(config) as f:
                data = json.load(f)
            self.assertEqual(data, {"appearance": "dark", "pointer_acceleration": "unlockedcursor",
                                    "close_on_leave": False, "title_bar": "hidden"})

    def test_cordial_config_rejects_invalid_json_without_overwriting_it(self):
        from rerdp.cordial_launch import configure_pointer_acceleration
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "shell.json")
            with open(path, "w") as f:
                f.write("invalid")
            with self.assertRaises(ValueError):
                configure_pointer_acceleration(path)
            with open(path) as f:
                self.assertEqual(f.read(), "invalid")

    def test_cordial_prepares_native_and_system_flatpak_preferences(self):
        from rerdp.cordial_launch import prepare_session_configs
        with tempfile.TemporaryDirectory() as d:
            native = os.path.join(d, ".config", "cordial", "shell.json")
            flatpak = os.path.join(d, ".var", "app", "io.github.luohoa97.Cordial", "config", "cordial", "shell.json")
            os.makedirs(os.path.dirname(flatpak))
            with open(flatpak, "w") as f:
                json.dump({"appearance": "dark", "pointer_acceleration": "always", "title_bar": "compact"}, f)
            paths = prepare_session_configs(d)
            self.assertEqual(set(paths), {native, flatpak})
            for path in paths:
                with open(path) as f:
                    data = json.load(f)
                self.assertEqual(data["pointer_acceleration"], "unlockedcursor")
                self.assertEqual(data["title_bar"], "hidden")
            with open(flatpak) as f:
                self.assertEqual(json.load(f)["appearance"], "dark")

    def test_cordial_launch_prefers_native_then_system_flatpak(self):
        from rerdp.cordial_launch import APP_ID, launch_target
        self.assertEqual(launch_target("/usr/bin/cordial", "/usr/bin/flatpak", True), ["/usr/bin/cordial"])
        self.assertEqual(launch_target(None, "/usr/bin/flatpak", True),
                         ["/usr/bin/flatpak", "run", "--system", "--socket=x11", "--nosocket=wayland",
                          "--env=CORDIAL_X11=1", "--env=CORDIAL_TITLE_BAR=hidden",
                          "--env=CORDIAL_POINTER_ACCEL=unlockedcursor", APP_ID])
        self.assertIsNone(launch_target(None, "/usr/bin/flatpak", False))

    def test_cordial_flatpak_launch_passes_titlebar_policy_into_sandbox(self):
        from rerdp import cordial_launch as launcher
        with tempfile.TemporaryDirectory() as home:
            path = launcher.flatpak_config_path(home)
            with patch.dict(os.environ, {"HOME": home, "CORDIAL_TITLE_BAR": "compact"}), \
                    patch.object(launcher.shutil, "which", side_effect=[None, "/usr/bin/flatpak"]), \
                    patch.object(launcher.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as info, \
                    patch.object(launcher.os, "execvpe") as execute:
                self.assertEqual(launcher.main([]), 0)
            info.assert_called_once_with(
                ["/usr/bin/flatpak", "info", "--system", "--show-ref", launcher.APP_ID],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            executable, command, env = execute.call_args.args
            self.assertEqual(executable, "/usr/bin/flatpak")
            self.assertEqual(command, [executable, "run", "--system", "--socket=x11",
                                      "--nosocket=wayland", "--env=CORDIAL_X11=1",
                                      "--env=CORDIAL_TITLE_BAR=hidden",
                                      "--env=CORDIAL_POINTER_ACCEL=unlockedcursor", launcher.APP_ID])
            self.assertEqual(env["CORDIAL_TITLE_BAR"], "hidden")
            with open(path) as f:
                self.assertEqual(json.load(f)["title_bar"], "hidden")

    def test_cordial_bad_config_does_not_block_titlebar_environment(self):
        from rerdp import cordial_launch as launcher
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "shell.json")
            with open(path, "w") as f:
                f.write("invalid")
            with patch.object(launcher.shutil, "which", side_effect=["/usr/bin/cordial", None]), \
                    patch.object(launcher, "config_path", return_value=path), \
                    patch.object(launcher.os, "execvpe") as execute, \
                    patch("sys.stderr"):
                self.assertEqual(launcher.main([]), 0)
            self.assertEqual(execute.call_args.args[2]["CORDIAL_TITLE_BAR"], "hidden")
            with open(path) as f:
                self.assertEqual(f.read(), "invalid")

    def test_cordial_missing_install_does_not_exec_or_modify_configs(self):
        from rerdp import cordial_launch as launcher
        with patch.object(launcher.shutil, "which", return_value=None), \
                patch.object(launcher.os.path, "exists", return_value=False), \
                patch.object(launcher, "configure_pointer_acceleration") as configure, \
                patch.object(launcher.os, "execvpe") as execute, \
                patch("sys.stderr"):
            self.assertEqual(launcher.main([]), 127)
        configure.assert_not_called()
        execute.assert_not_called()


class CordialUpdateCompat(unittest.TestCase):
    def test_installed_app_id_accepts_legacy_misspelled_id(self):
        from rerdp import cordial_launch as launcher
        answers = []
        def fake_run(cmd, **kwargs):
            if cmd[:2] == ["/usr/bin/flatpak", "info"]:
                answers.append(cmd[2])
                return subprocess.CompletedProcess(cmd, 0 if cmd[2] == "io.github.luohua97.Cordial" else 1)
            return subprocess.CompletedProcess(cmd, 1)
        with patch.object(launcher.subprocess, "run", side_effect=fake_run):
            self.assertEqual(launcher.installed_app_id("/usr/bin/flatpak"), "io.github.luohua97.Cordial")
        self.assertEqual(answers[:2], [launcher.APP_ID, "io.github.luohua97.Cordial"])

    def test_build_roots_follow_any_cordial_app_directory(self):
        from rerdp import cordial_launch as launcher
        with tempfile.TemporaryDirectory() as home:
            build = pathlib.Path(home) / ".var/app/io.github.luohoa97.Cordial.Nightly/data/cordial/builds/2.750"
            build.mkdir(parents=True)
            (build / "base.apk").write_bytes(b"apk")
            self.assertTrue(launcher.has_build(home))

    def test_session_configs_include_existing_legacy_cordial_id(self):
        from rerdp import cordial_launch as launcher
        with tempfile.TemporaryDirectory() as home:
            legacy = pathlib.Path(home) / ".var/app/io.github.luohua97.Cordial/config/cordial/shell.json"
            legacy.parent.mkdir(parents=True)
            paths = launcher.session_config_paths(home)
            self.assertIn(str(legacy), paths)
            self.assertIn(launcher.flatpak_config_path(home), paths)


class OwnerFlatpakExposure(unittest.TestCase):
    def test_owner_user_apps_and_runtimes_are_mounted_read_only(self):
        from rerdp import helper
        with tempfile.TemporaryDirectory() as root:
            owner_home = pathlib.Path(root) / "owner"
            app = owner_home / ".local/share/flatpak/app/io.github.luohoa97.Cordial/x86_64/stable"
            other = owner_home / ".local/share/flatpak/app/org.example.Other/x86_64/stable"
            runtime = owner_home / ".local/share/flatpak/runtime/org.gnome.Platform/x86_64/50"
            for path in (app, other, runtime):
                path.mkdir(parents=True)
            session_home = pathlib.Path(root) / "session"
            session_home.mkdir()
            pw = type("PW", (), {"pw_dir": str(session_home), "pw_uid": os.getuid(),
                                 "pw_gid": os.getgid(), "pw_name": "rerdp9"})()
            owner = type("PW", (), {"pw_dir": str(owner_home)})()
            calls = []
            def fake_run(cmd, **kwargs):
                calls.append(cmd)
                return subprocess.CompletedProcess(cmd, 0)
            with patch.object(helper.pwd, "getpwuid", return_value=owner), \
                    patch.object(helper.subprocess, "run", side_effect=fake_run):
                helper._expose_owner_flatpaks(pw, 4242)
            app_source = owner_home / ".local/share/flatpak/app/io.github.luohoa97.Cordial"
            runtime_source = owner_home / ".local/share/flatpak/runtime/org.gnome.Platform"
            self.assertTrue(any(c[:3] == ["mount", "--bind", str(app_source)] for c in calls))
            self.assertTrue(any(c[:3] == ["mount", "--bind", str(runtime_source)] for c in calls))
            self.assertFalse(any("Other" in " ".join(c) for c in calls))
            self.assertTrue(any(c[:3] == ["mount", "-o", "remount,bind,ro"] for c in calls))


class CordialProfileStatusRegression(unittest.TestCase):
    def test_profile_status_uses_the_session_entry_for_owner_flatpak_check(self):
        from types import SimpleNamespace
        from rerdp import helper
        with tempfile.TemporaryDirectory() as home:
            config = pathlib.Path(home) / ".config/rerdp"
            config.mkdir(parents=True)
            (config / "cordial-profile").write_text("main\n")
            pw = SimpleNamespace(pw_dir=home, pw_uid=os.getuid(), pw_gid=os.getgid(), pw_name="rerdp1")
            entry = {"owner": os.getuid()}
            lib = Mock()
            lib.catalog.return_value = {"profiles": [{"name": "main", "title": "main"}]}
            args = SimpleNamespace(action="status", user="rerdp1", profile=None, value=None,
                                   username=None, token=None, supervisor=None)
            with patch.object(helper, "managed", return_value=(entry, pw)), \
                    patch.object(helper, "caller_uid", return_value=os.getuid()), \
                    patch.object(helper, "_profile_library", return_value=lib), \
                    patch.object(helper, "_owner_flatpak_app", return_value=True), \
                    patch.object(helper.shutil, "which", return_value="/usr/bin/flatpak"):
                result = helper.cmd_profile(args)
        self.assertEqual(result["profile"]["name"], "main")
        self.assertEqual(result["missing"], [])


class CordialStartup(unittest.TestCase):
    def test_revo_default_is_the_flatpak_and_passes_the_helper_checks(self):
        from rerdp import client, settings, helper
        with tempfile.TemporaryDirectory() as d:
            old = settings.PATH
            settings.PATH = os.path.join(d, "settings.json")
            try:
                settings.save({"autostart": {"x1": {"revo": {"command": "touch /tmp/custom", "enabled": True, "delay": 45}}}})
                cfg = client.autostart_config("x1")
                client.save_autostart("x1", "revo", command="touch /tmp/also-custom")
                cfg_after_edit = client.autostart_config("x1")
            finally:
                settings.PATH = old
        self.assertEqual(cfg["revo"]["command"], "/usr/bin/rerdp revo")
        self.assertEqual(cfg_after_edit["revo"]["command"], cfg["revo"]["command"])
        self.assertTrue(cfg["revo"]["enabled"])
        apps = helper._clean_apps(json.dumps({"apps": [{"id": "revo", "command": cfg["revo"]["command"], "delay": 45}]}))
        line = f"( sleep 45; {apps[0]['command']} ) >> /dev/null 2>&1 &\n"
        self.assertEqual(subprocess.run(["sh", "-n"], input=line, text=True).returncode, 0)

    def test_xfce_uses_the_session_manager_on_the_existing_xvnc_display(self):
        from rerdp import helper
        launcher = os.path.join(os.path.dirname(__file__), "..", "src", "rerdp", "data", "session-launcher.sh")
        with open(launcher, encoding="utf-8") as f:
            script = f.read()
        self.assertEqual(helper.DESKTOP_CMD["xfce"], "xfce4-session")
        self.assertEqual(helper.DESKTOP_READY_TIMEOUT, 75)
        self.assertIn("xfce) SESSION=(xfce4-session)", script)
        self.assertIn("preparing $DE desktop", script)
        self.assertIn("launching ${SESSION[0]} on $DISPLAY", script)
        self.assertIn("session manager exited with status $rc", script)
        self.assertNotIn("xfce) SESSION=(startxfce4)", script)

    def test_desktop_without_its_window_manager_is_missing(self):
        from rerdp import helper
        with patch.object(helper.shutil, "which", side_effect=lambda c: None if c == "marco" else "/usr/bin/" + c):
            self.assertEqual(helper.desktop_missing("mate"), ["marco"])
            self.assertEqual(helper.desktop_missing("xfce"), [])
            self.assertEqual(helper.desktop_missing("lxqt"), [])

    def test_create_never_deletes_a_home_left_by_an_older_account(self):
        from rerdp import helper
        with tempfile.TemporaryDirectory() as home, patch.object(helper, "Registry") as registry, \
                patch.object(helper, "caller_uid", return_value=1000), patch.object(helper, "loginhide"), \
                patch.object(helper, "_user_exists", return_value=False), \
                patch.object(helper, "_group_exists", return_value=False), \
                patch.object(helper, "alloc_display", return_value=101), \
                patch.object(helper.sys, "stdin", Mock(read=lambda: "long-password\n")), \
                patch.object(helper.pwd, "getpwnam", return_value=types.SimpleNamespace(
                    pw_dir=home, pw_uid=os.getuid() + 1, pw_gid=1)), \
                patch.object(helper, "run") as run:
            registry.return_value.locked.return_value = tempfile.TemporaryDirectory()
            registry.return_value.load.return_value = []
            args = types.SimpleNamespace(name="Bot", user="bot1", geometry="1366x768", desktop="mate",
                                         allow_short_password=False)
            self.assertRaisesRegex(helper.HelperError, "older account", helper.cmd_create, args)
            deletions = [c.args[0] for c in run.call_args_list if c.args[0][0] == "userdel"]
            self.assertEqual(deletions[0], ["userdel", "bot1"])
            registry.return_value.save.assert_not_called()

    def test_delete_unmounts_shared_folders_before_removing_the_home(self):
        from rerdp import helper
        pw = types.SimpleNamespace(pw_dir="/home/rt1", pw_uid=1201)
        entry = {"username": "rt1", "uid": 1201}
        for still_mounted in (False, True):
            left = [["/home/rt1/a", "/home/rt1/a/b"], ["/home/rt1/a"] if still_mounted else []]
            with self.subTest(still_mounted=still_mounted), patch.object(helper, "Registry") as registry, \
                    patch.object(helper, "find_entry", return_value=entry), \
                    patch.object(helper, "_user_exists", side_effect=[True, False]), \
                    patch.object(helper, "managed", return_value=(entry, pw)), \
                    patch.object(helper, "_stop", return_value=[]), patch.object(helper, "_tidy"), \
                    patch.object(helper.cordial_profiles, "mounts_under", side_effect=left), \
                    patch.object(helper, "run") as run:
                registry.return_value.locked.return_value = tempfile.TemporaryDirectory()
                registry.return_value.load.return_value = [entry]
                args = types.SimpleNamespace(user="rt1", confirm=True)
                if still_mounted:
                    self.assertRaisesRegex(helper.HelperError, "nothing was deleted", helper.cmd_delete, args)
                else:
                    helper.cmd_delete(args)
                calls = [c.args[0] for c in run.call_args_list]
            self.assertEqual(calls[:2], [["umount", "/home/rt1/a/b"], ["umount", "/home/rt1/a"]])
            self.assertEqual(["userdel", "-r", "rt1"] in calls, not still_mounted)

    def test_pkexec_failures_say_what_went_wrong(self):
        from rerdp import client
        prefix = "Error executing command as another user: "
        for code, stderr, text in ((126, prefix + "Request dismissed", "prompt was closed"),
                                   (127, prefix + "Not authorized", "password was wrong"),
                                   (127, prefix + "No authentication agent found.", "no polkit agent"),
                                   (127, "Error executing /x: No such file", "No such file")):
            with self.subTest(stderr=stderr), \
                    patch.object(client, "_helper_cmd", return_value=["pkexec", "x"]), \
                    patch.object(client, "_start_polkit_agent", return_value=False), \
                    patch("rerdp.webhook.notify_error"), \
                    patch.object(client.subprocess, "run", return_value=types.SimpleNamespace(
                        returncode=code, stdout="", stderr=stderr)), \
                    self.assertRaisesRegex(client.HelperFailed, text):
                client.call("admin", "create")

    def test_missing_polkit_agent_is_started_and_the_call_retried(self):
        from rerdp import client
        failed = types.SimpleNamespace(returncode=127, stdout="",
                                       stderr="Error creating textual authentication agent: no tty")
        ok = types.SimpleNamespace(returncode=0, stdout='{"ok": true}\n', stderr="")
        with patch.object(client, "_helper_cmd", return_value=["pkexec", "x"]), \
                patch.object(client, "_start_polkit_agent", return_value=True) as start, \
                patch.object(client.subprocess, "run", side_effect=[failed, ok]) as run:
            self.assertTrue(client.call("admin", "create", stdin="secret\n")["ok"])
        start.assert_called_once()
        self.assertEqual([c.kwargs["input"] for c in run.call_args_list], ["secret\n"] * 2)

    def test_polkit_agent_prefers_mate_and_skips_uninstalled(self):
        from rerdp import client
        with tempfile.TemporaryDirectory() as d:
            paths = []
            for name, command in (("polkit-kde", "/bin/true kde"), ("polkit-mate", "/bin/true mate")):
                paths.append(os.path.join(d, name + ".desktop"))
                with open(paths[-1], "w") as f:
                    f.write(f"[Desktop Entry]\nExec={command}\n")
            with patch.object(client.glob, "glob", return_value=paths), patch.object(client.time, "sleep"), \
                    patch.object(client.subprocess, "Popen") as popen:
                self.assertTrue(client._start_polkit_agent())
                self.assertEqual(popen.call_args.args[0], ["/bin/true", "mate"])
                popen.reset_mock()
                with patch.object(client.shutil, "which", return_value=None):
                    self.assertFalse(client._start_polkit_agent())
                popen.assert_not_called()

    def test_cinnamon_and_lxqt_are_wired_end_to_end(self):
        from rerdp import helper
        from rerdp import validate as V
        launcher = os.path.join(os.path.dirname(__file__), "..", "src", "rerdp", "data", "session-launcher.sh")
        with open(launcher, encoding="utf-8") as f:
            script = f.read()
        for desktop, command in (("cinnamon", "cinnamon-session"), ("lxqt", "lxqt-session")):
            self.assertIn(desktop, V.DESKTOPS)
            self.assertEqual(helper.DESKTOP_CMD[desktop], command)
            self.assertIn(desktop, helper.DESKTOP_PROCESSES)
            self.assertIn(command, script)
        self.assertIn("cinnamon-session-binary", helper.DESKTOP_PROCESSES["cinnamon"])

    def test_compositor_migration_cannot_block_desktop_start(self):
        launcher = os.path.join(os.path.dirname(__file__), "..", "src", "rerdp", "data", "session-launcher.sh")
        with open(launcher, encoding="utf-8") as f:
            script = f.read()
        self.assertEqual(script.count("timeout 10s dbus-run-session"), 8)
        self.assertEqual(script.count("</dev/null >/dev/null 2>&1 &"), 5)
        self.assertLess(script.index('echo "ReRDP: launching'), script.index('"${SESSION[@]}"; rc=$?'))


class ThemeDefinitions(unittest.TestCase):
    def test_neutral_themes_are_solid_and_have_distinct_surfaces(self):
        try:
            from rerdp.gui import BASIC_THEMES, GRADIENT_THEMES, SOLID_THEMES, THEMES, theme_css
        except (ImportError, ValueError) as exc:
            self.skipTest(f"GTK bindings unavailable: {exc}")
        self.assertEqual(set(SOLID_THEMES), {"gnome", "white", "slate"})
        self.assertEqual(set(BASIC_THEMES), set(SOLID_THEMES))
        self.assertEqual(set(BASIC_THEMES) | set(GRADIENT_THEMES), set(THEMES))
        self.assertEqual(THEMES["graphite"][0], "Titanium")
        self.assertEqual(THEMES["mono"][0], "Carbon")
        for name, values in SOLID_THEMES.items():
            css = theme_css(name).decode()
            self.assertNotIn("linear-gradient", css)
            self.assertIn(f"background-color: {values['background']}", css)
            self.assertIn(f"background-color: {values['panel']}", css)

    def test_theme_styles_the_adw_widgets(self):
        try:
            from rerdp.gui import theme_css
        except (ImportError, ValueError) as exc:
            self.skipTest(f"GTK bindings unavailable: {exc}")
        css = theme_css("slate").decode()
        self.assertIn(".session-card", css)
        self.assertIn(".settings-sidebar", css)
        self.assertIn(".status-running", css)
        self.assertNotIn("linear-gradient", css)


class LauncherGpuArgs(unittest.TestCase):
    """Runs the real launcher script with fake Xvnc/xauth/... programs and checks the Xvnc command line."""
    LAUNCHER = os.path.join(os.path.dirname(__file__), "..", "src", "rerdp", "data", "session-launcher.sh")

    def run_launcher(self, node, advertise=True):
        with tempfile.TemporaryDirectory() as d:
            bindir = os.path.join(d, "bin")
            os.makedirs(bindir)
            config = os.path.join(d, ".config", "rerdp")
            os.makedirs(config)
            for desktop in ("mate", "xfce"):
                open(os.path.join(config, f".{desktop}-compositor-restored"), "w").close()

            def w(name, body):
                p = os.path.join(bindir, name)
                with open(p, "w") as f:
                    f.write("#!/bin/sh\n" + body)
                os.chmod(p, 0o755)
            help_line = "echo '-rendernode path'" if advertise else "echo 'nothing special'"
            w("Xvnc", f'if [ "$1" = "-help" ]; then {help_line}; exit 0; fi\nfor a in "$@"; do printf "[%s]\\n" "$a"; done > "$ARGS_FILE"\nexec sleep 1\n')
            for n, body in (("xauth", "exit 0\n"), ("mcookie", "echo deadbeef\n"), ("xdpyinfo", "exit 0\n"), ("dbus-run-session", "exit 0\n")):
                w(n, body)
            env = {"PATH": bindir + ":" + os.environ["PATH"], "HOME": d, "ARGS_FILE": os.path.join(d, "args"),
                   "RERDP_DISPLAY": ":199", "RERDP_SOCK": os.path.join(d, "s.sock"), "RERDP_DESKTOP": "xfce"}
            if node is not None:
                env["RERDP_RENDERNODE"] = node
            subprocess.run(["bash", self.LAUNCHER], env=env, timeout=30, capture_output=True)
            with open(os.path.join(d, "args")) as f:
                return f.read().split("\n")

    def test_automatic_passes_no_flag(self):
        a = self.run_launcher(None)
        self.assertNotIn("[-rendernode]", a)
        self.assertIn("[-AcceptPointerEvents]", a)

    def test_software_disables_dri3(self):
        a = self.run_launcher("none")
        i = a.index("[-rendernode]")
        self.assertEqual(a[i + 1], "[]")

    def test_a_specific_node_is_passed(self):
        a = self.run_launcher("/dev/dri/renderD129")
        self.assertEqual(a[a.index("[-rendernode]") + 1], "[/dev/dri/renderD129]")

    def test_older_xvnc_without_the_option_is_left_alone(self):
        self.assertNotIn("[-rendernode]", self.run_launcher("none", advertise=False))

    def test_solid_wallpaper_is_shipped_and_reapplied_each_session(self):
        import struct
        data = os.path.join(os.path.dirname(__file__), "..", "src", "rerdp", "data")
        with open(os.path.join(data, "rerdp-wallpaper.png"), "rb") as f:
            png = f.read()
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">II", png[16:24]), (1366, 768))
        self.assertLess(len(png), 100_000)
        with open(os.path.join(data, "session-launcher.sh"), encoding="utf-8") as f:
            script = f.read()
        self.assertIn("org.mate.background picture-filename", script)
        self.assertIn("/backdrop/screen0/monitorVNC-0/workspace", script)
        self.assertIn("org.mate.screensaver lock-enabled false", script)
        self.assertIn("org.mate.screensaver idle-activation-enabled false", script)
        self.assertIn("xfce4-screensaver -p /lock/enabled", script)
        self.assertIn("org.cinnamon.desktop.screensaver lock-enabled false", script)
        self.assertIn("org.gnome.desktop.screensaver lock-enabled false", script)
        self.assertIn("xset s off -dpms", script)
        # A theme or desktop reset puts the stock photo back; the marker made
        # that permanent. Apply every session instead.
        self.assertNotIn("-wallpaper-set", script)
        with open(os.path.join(data, "..", "helper.py"), encoding="utf-8") as f:
            self.assertIn('"rerdp-wallpaper.png"', f.read())


class LoginScreen(unittest.TestCase):
    def test_system_account_is_added_without_losing_other_keys(self):
        from rerdp.loginhide import with_system_account as w
        self.assertEqual(w(""), "[User]\nSystemAccount=true\n")
        self.assertEqual(w("[User]\nLanguage=pl_PL.UTF-8\n"), "[User]\nSystemAccount=true\nLanguage=pl_PL.UTF-8\n")
        self.assertEqual(w("[User]\nSystemAccount=false\nIcon=/x\n"), "[User]\nSystemAccount=true\nIcon=/x\n")
        self.assertEqual(w("[Other]\nSystemAccount=false\n"), "[User]\nSystemAccount=true\n[Other]\nSystemAccount=false\n")
        once = w("[User]\nIcon=/x\n")
        self.assertEqual(w(once), once)

    def test_hide_and_unhide_write_a_private_file_and_skip_missing_accountsservice(self):
        import stat
        from rerdp import loginhide
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(loginhide.hide("rerdp1", d))
            path = os.path.join(d, "rerdp1")
            with open(path) as f:
                self.assertEqual(f.read(), "[User]\nSystemAccount=true\n")
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertTrue(loginhide.hide("rerdp1", d))
            self.assertEqual(os.listdir(d), ["rerdp1"])
            loginhide.unhide("rerdp1", d)
            self.assertEqual(os.listdir(d), [])
            loginhide.unhide("rerdp1", d)
        self.assertFalse(loginhide.hide("rerdp1", "/nonexistent-accountsservice-dir"))
        for bad in ("../x", "a/b", "ROOT"):
            with self.assertRaises(V.ValidationError):
                loginhide.hide(bad, "/tmp")

    def test_create_hides_before_useradd_and_delete_and_rollback_unhide(self):
        import re
        with open(os.path.join(os.path.dirname(__file__), "..", "src", "rerdp", "helper.py")) as f:
            src = f.read()
        create = src[src.index("def cmd_create"):src.index("def cmd_start")]
        self.assertLess(create.index("loginhide.hide(user)"), create.index('"useradd"'))
        self.assertGreaterEqual(len(re.findall(r"loginhide\.unhide\(user\)", create)), 2)
        tidy = src[src.index("def _tidy"):src.index("def cmd_delete")]
        self.assertIn("loginhide.unhide(user)", tidy)
        start = src[src.index("def cmd_start"):src.index("def cmd_stop")]
        self.assertIn("loginhide.hide(user)", start)

    def test_migration_hides_only_accounts_that_are_ours(self):
        from types import SimpleNamespace
        from rerdp import installer, loginhide
        entries = [{"username": "rerdp1", "uid": 1201}, {"username": "rerdp2", "uid": 1202},
                   {"username": "gone1", "uid": 1203}, {"username": "rerdp3", "uid": 1204}]
        users = {"rerdp1": SimpleNamespace(pw_gecos="ReRdp-managed", pw_uid=1201),
                 "rerdp2": SimpleNamespace(pw_gecos="Somebody", pw_uid=1202),
                 "rerdp3": SimpleNamespace(pw_gecos="ReRdp-managed", pw_uid=9999)}

        def getpwnam(name):
            if name not in users:
                raise KeyError(name)
            return users[name]
        with patch("rerdp.registry.Registry.load", return_value=entries), patch("pwd.getpwnam", getpwnam), \
                patch.object(loginhide, "hide") as hide:
            installer.migrate_state()
        self.assertEqual([c.args[0] for c in hide.call_args_list], ["rerdp1"])


class Ownership(unittest.TestCase):
    def managed(self, owner, caller, role):
        from types import SimpleNamespace
        from rerdp import helper
        e = {"name": "Macro 1", "username": "rt1", "uid": 1500, "owner": owner}
        pw = SimpleNamespace(pw_gecos=helper.MARKER, pw_uid=1500)
        reg = SimpleNamespace(load=lambda: [e])
        with patch.object(helper, "ROLE", role), patch.object(helper.pwd, "getpwnam", return_value=pw), \
                patch.object(helper, "caller_uid", return_value=caller):
            return helper.managed(reg, "rt1")

    def test_password_free_entry_point_only_reaches_own_sessions(self):
        from rerdp import helper
        self.assertTrue(self.managed(owner=1000, caller=1000, role="session"))
        self.assertTrue(self.managed(owner=None, caller=1001, role="session"))
        self.assertTrue(self.managed(owner=1000, caller=1001, role="admin"))
        with self.assertRaises(helper.HelperError):
            self.managed(owner=1000, caller=1001, role="session")

    def test_window_lists_only_own_and_unowned_sessions(self):
        from rerdp import client
        regs = [{"username": u, "owner": o} for u, o in (("a1", 1000), ("b1", 1001), ("old", None))]
        with patch.object(client.Registry, "load", return_value=regs), patch.object(client, "listening", return_value=set()), \
                patch("os.getuid", return_value=1000, create=True), patch("os.geteuid", return_value=1000, create=True):
            self.assertEqual([s["username"] for s in client.sessions()], ["a1", "old"])
        with patch.object(client.Registry, "load", return_value=regs), patch.object(client, "listening", return_value=set()), \
                patch("os.getuid", return_value=0, create=True), patch("os.geteuid", return_value=0, create=True):
            self.assertEqual(len(client.sessions()), 3)


class KeepAlive(unittest.TestCase):
    """Xvnc drops to 1 frame per second with no client, so every session keeps one of its own connected."""
    DATA = os.path.join(os.path.dirname(__file__), "..", "src", "rerdp", "data")

    def test_handshake_is_shared_and_requests_incremental_updates(self):
        import runpy
        import socket
        import struct
        import threading
        hold = runpy.run_path(os.path.join(self.DATA, "keepalive.py"))["hold"]
        client, server = socket.socketpair()
        client.settimeout(10)
        server.settimeout(10)
        t = threading.Thread(target=hold, args=(client, 0.05), daemon=True)
        t.start()

        def recv(n):
            out = b""
            while len(out) < n:
                out += server.recv(n - len(out))
            return out
        server.sendall(b"RFB 003.008\n")
        self.assertEqual(recv(12), b"RFB 003.008\n")
        server.sendall(bytes([1, 1]))
        self.assertEqual(recv(1), bytes([1]))
        server.sendall(bytes(4))
        self.assertEqual(recv(1), bytes([1]))
        server.sendall(struct.pack("!HH", 1280, 800) + bytes(16) + struct.pack("!I", 4) + b"test")
        self.assertEqual(recv(20), struct.pack("!BxH4i", 2, 4, -239, 1, 5, 0))
        self.assertEqual(recv(10), struct.pack("!BBHHHH", 3, 0, 0, 0, 1, 1))
        server.sendall(bytes([2]) * 5000)
        self.assertEqual(recv(10), struct.pack("!BBHHHH", 3, 1, 0, 0, 1, 1))
        self.assertTrue(t.is_alive())
        server.close()
        t.join(10)
        self.assertFalse(t.is_alive())
        client.close()

    def test_the_launcher_starts_it_and_the_helper_ships_and_removes_it(self):
        with open(os.path.join(self.DATA, "session-launcher.sh")) as f:
            launcher = f.read()
        self.assertIn('/keepalive.py" "$RERDP_SOCK"', launcher)
        self.assertLess(launcher.index("xdpyinfo"), launcher.index("keepalive.py"))
        self.assertLess(launcher.index("keepalive.py"), launcher.index('"${SESSION[@]}"; rc='))
        with open(os.path.join(self.DATA, "..", "helper.py")) as f:
            helper = f.read()
        self.assertEqual(helper.count('"keepalive.py"'), 3)

    def test_a_viewer_window_cannot_resize_the_session(self):
        from rerdp import client
        with patch.object(client, "probe", return_value=True), \
                patch.object(client.camera, "status", return_value={"active": False}), \
                patch.object(client.subprocess, "Popen") as popen:
            client.open_viewer("rt1", clipboard=False)
        args = popen.call_args[0][0]
        self.assertIn("-RemoteResize=0", args)
        self.assertIn("-Shared", args)


class SocketAccess(unittest.TestCase):
    def test_root_never_sets_an_acl_through_the_session_owned_socket_path(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "src", "rerdp", "helper.py")) as f:
            src = f.read()
        self.assertNotIn('f"u:{caller}:rw", sock', src)
        with open(os.path.join(os.path.dirname(__file__), "..", "src", "rerdp", "data", "session-launcher.sh")) as f:
            launcher = f.read()
        self.assertIn("-rfbunixmode 0666", launcher)
        self.assertIn("-Log '*:stderr:30'", launcher)



class SoberAudio(unittest.TestCase):
    def test_sober_keeps_the_dummy_audio_driver_when_revo_starts_it(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "src", "rerdp",
                               "data", "session-launcher.sh")) as f:
            launcher = f.read()
        self.assertIn("flatpak override --user", launcher)
        self.assertIn("SDL_AUDIODRIVER=dummy", launcher)
        self.assertIn("SDL_AUDIO_DRIVER=dummy", launcher)
        self.assertIn("org.vinegarhq.Sober", launcher)


class EulaAndGpu(unittest.TestCase):
    def test_eula_blocks_first_run_and_has_no_revo_risk(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "src", "rerdp", "gui.py")) as f:
            gui = f.read()
        self.assertIn("eula_seen", gui)
        self.assertIn("ban your account", gui)
        self.assertIn("PolyForm Noncommercial License 1.0.0", gui)
        self.assertNotIn("multiple instances, Revo", gui)
        self.assertNotIn("Revo (Revolution Macro) is a", gui)
        from rerdp import settings
        self.assertFalse(settings.DEFAULTS["eula_seen"])

    def test_sober_multi_instance_is_gone(self):
        from rerdp import settings
        self.assertNotIn("sober_multi", settings.DEFAULTS)
        with open(os.path.join(os.path.dirname(__file__), "..", "src", "rerdp", "data", "session-launcher.sh")) as f:
            launcher = f.read()
        self.assertNotIn("RERDP_SOBER_MULTI", launcher)
        with open(os.path.join(os.path.dirname(__file__), "..", "src", "rerdp", "cordial_compat.py")) as f:
            src = f.read()
        self.assertNotIn("sober-forward", src)
        self.assertNotIn("sober-multi.sock", src)

    def test_card_gpu_label_never_says_auto(self):
        from unittest.mock import patch as _patch
        from rerdp import client
        nodes = [("/dev/dri/renderD128", "renderD128 (nvidia)")]
        with _patch.object(client, "render_nodes", return_value=nodes), \
                _patch.object(client, "game_gpu", return_value="auto"), \
                _patch.object(client, "gpu_mode", return_value="off"), \
                _patch.object(client, "gpu_display_name", side_effect=lambda p: "RTX 4070" if p == nodes[0][0] else p):
            self.assertEqual(client.card_gpu_label("rt1"), "RTX 4070")
        with _patch.object(client, "render_nodes", return_value=[]), \
                _patch.object(client, "game_gpu", return_value="auto"), \
                _patch.object(client, "gpu_mode", return_value="auto"):
            self.assertEqual(client.card_gpu_label("rt1"), "Software")


class SessionOrderSetting(unittest.TestCase):
    def test_session_order_is_saved_and_validated(self):
        from rerdp import settings
        with tempfile.TemporaryDirectory() as home:
            with patch.object(settings, "PATH", os.path.join(home, "settings.json")):
                state = settings.load()
                self.assertEqual(state["session_order"], [])
                state["session_order"] = ["rt2", "rt1"]
                settings.save(state)
                self.assertEqual(settings.load()["session_order"], ["rt2", "rt1"])
                with open(settings.PATH) as stream:
                    data = json.load(stream)
                data["session_order"] = "bad"
                with open(settings.PATH, "w") as stream:
                    json.dump(data, stream)
                self.assertEqual(settings.load()["session_order"], [])


class RuntimeTick(unittest.TestCase):
    def test_cordial_profile_form_presents_on_picker_dialog(self):
        text = pathlib.Path(__file__).resolve().parents[1].joinpath("src/rerdp/gui.py").read_text()
        self.assertIn("self.d.present(self.parent)", text)
        self.assertIn("parent=self.d", text)
        self.assertIn("def open_form(self, profile=None):", text)
    """The main window refreshes every second so runtime labels show 1s, 2s, 3s..."""

    def test_main_window_refreshes_every_second(self):
        path = pathlib.Path(__file__).resolve().parents[1] / "src/rerdp/gui.py"
        text = path.read_text()
        self.assertIn("GLib.timeout_add_seconds(1,", text)
        self.assertIn("GLib.timeout_add_seconds(self._preview_interval, self.refresh_previews)", text)

    def test_create_dialog_presents_on_main_window(self):
        text = pathlib.Path(__file__).resolve().parents[1].joinpath("src/rerdp/gui.py").read_text()
        block = text[text.index("class CreateDialog:"):text.index("class CordialProfileForm:")]
        self.assertIn("self.d.present(self.win)", block)
        self.assertNotIn("self.picker", block)
        self.assertNotIn("self.parent", block)


class PackageManaged(unittest.TestCase):
    def test_package_marker_blocks_self_update_and_rollback(self):
        from rerdp import installer, paths
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "package-managed"), "w") as stream:
                stream.write("pacman\n")
            with patch.object(installer, "LIB", root), patch.object(paths, "LIB", root):
                self.assertTrue(paths.package_managed())
                self.assertTrue(installer.package_managed())
                with self.assertRaises(installer.InstallError):
                    installer.update_from_archive("/nonexistent.tar.gz")
                with self.assertRaises(installer.InstallError):
                    installer.rollback()


if __name__ == "__main__":
    unittest.main()
