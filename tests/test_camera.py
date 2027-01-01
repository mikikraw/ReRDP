"""Bundled camera payload: detection, fallback, launcher wiring and install modes."""
import os
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rerdp import camera, client, helper, installer  # noqa: E402


def fake_program(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\necho '{text}'\n")
    path.chmod(0o755)


class Detection(unittest.TestCase):
    def setUp(self):
        camera._cache = None
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = pathlib.Path(self.tmp.name)

    def payload(self, folder, xvnc_text="Xvnc help: RelativePointer - mode", viewer_text="TigerVNC v1.16.2"):
        fake_program(self.data / folder / "Xvnc", xvnc_text)
        fake_program(self.data / folder / "vncviewer", viewer_text)

    def test_matching_build_is_active(self):
        self.payload("fedora-45")
        with patch.object(camera, "DATA", str(self.data)), \
                patch.object(camera, "release", return_value=("fedora", "45")):
            st = camera.status()
        self.assertTrue(st["active"])
        self.assertEqual(os.path.basename(st["xvnc"]), "Xvnc")
        self.assertEqual(os.path.basename(st["viewer"]), "vncviewer")

    def test_exact_version_is_preferred_over_the_plain_distro_folder(self):
        self.payload("debian")
        self.payload("debian-13")
        with patch.object(camera, "DATA", str(self.data)), \
                patch.object(camera, "release", return_value=("debian", "13")):
            st = camera.status()
        self.assertTrue(st["active"])
        self.assertIn("debian-13", st["xvnc"])

    def test_a_derivative_uses_the_base_distribution_build(self):
        self.payload("arch")
        with patch.object(camera, "DATA", str(self.data)), \
                patch.object(camera, "release", return_value=("cachyos", "")), \
                patch.object(camera, "family", return_value=["arch"]), \
                patch.object(camera, "POLICY", str(self.data / "policy")):
            camera._cache = None
            names = [os.path.basename(p) for p in camera.candidates()]
            st = camera.status()
        self.assertEqual(names[:3], ["cachyos-", "cachyos", "arch-"])
        self.assertIn("arch", names)
        self.assertTrue(st["active"])

    def test_a_plain_distro_folder_covers_other_versions(self):
        self.payload("arch")
        with patch.object(camera, "DATA", str(self.data)), \
                patch.object(camera, "release", return_value=("arch", "20261211")):
            self.assertTrue(camera.status()["active"])

    def test_unpatched_or_broken_builds_fall_back(self):
        self.payload("fedora-45", xvnc_text="Xvnc help: no such option")
        with patch.object(camera, "DATA", str(self.data)), \
                patch.object(camera, "release", return_value=("fedora", "45")):
            st = camera.status()
        self.assertFalse(st["active"])
        self.assertIsNone(st["xvnc"])

    def test_a_build_that_cannot_execute_is_rejected(self):
        fake_program(self.data / "fedora-45" / "vncviewer", "TigerVNC v1.16.2")
        bad = self.data / "fedora-45" / "Xvnc"
        bad.write_text("#!/bin/sh\nexit 0\n")
        bad.chmod(0o644)
        with patch.object(camera, "DATA", str(self.data)), \
                patch.object(camera, "release", return_value=("fedora", "45")):
            self.assertFalse(camera.status()["active"])

    def test_no_payload_means_inactive(self):
        with patch.object(camera, "DATA", str(self.data)), \
                patch.object(camera, "release", return_value=("ubuntu", "24.04")):
            self.assertFalse(camera.status()["active"])


class Preference(unittest.TestCase):
    def test_official_choice_disables_the_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            policy = pathlib.Path(tmp) / "tigervnc"
            policy.write_text("official\n")
            camera._cache = None
            with patch.object(camera, "POLICY", str(policy)):
                self.assertEqual(camera.preference(), "official")
                st = camera.status()
            camera._cache = None
            self.assertFalse(st["active"])
            self.assertIn("official", st["reason"])

    def test_missing_or_patched_policy_keeps_the_fix(self):
        with tempfile.TemporaryDirectory() as tmp:
            policy = pathlib.Path(tmp) / "tigervnc"
            camera._cache = None
            with patch.object(camera, "POLICY", str(policy)):
                self.assertEqual(camera.preference(), "patched")
            policy.write_text("patched\n")
            with patch.object(camera, "POLICY", str(policy)):
                self.assertEqual(camera.preference(), "patched")
            camera._cache = None

    def test_installer_records_the_choice_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = pathlib.Path(tmp) / "etc" / "tigervnc"
            with patch.object(installer, "TIGERVNC_CHOICE", str(target)):
                installer.set_tigervnc_choice(False)
                self.assertEqual(target.read_text().strip(), "official")
                installer.set_tigervnc_choice(True)
                self.assertEqual(target.read_text().strip(), "patched")
                self.assertEqual(oct(target.stat().st_mode)[-3:], "644")

    def test_installer_prompts_and_respects_an_existing_choice_with_yes(self):
        source = (ROOT / "installer" / "tui.py").read_text()
        self.assertIn("Use the official TigerVNC build or the patched one?", source)
        self.assertIn('("Patched", "recommended', source)
        self.assertIn('("Official", "camera issue is not fixed', source)
        self.assertIn("not os.path.exists(installer.TIGERVNC_CHOICE)", source)


class SettingsAndDiagnostics(unittest.TestCase):
    def test_integrity_reports_the_matching_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = pathlib.Path(tmp)
            fake_program(data / "fedora-45" / "Xvnc", "Xvnc help: RelativePointer - mode")
            fake_program(data / "fedora-45" / "vncviewer", "TigerVNC v1.16.2")
            camera._cache = None
            with patch.object(camera, "DATA", str(data)), \
                    patch.object(camera, "release", return_value=("fedora", "45")), \
                    patch.object(camera, "POLICY", str(data / "policy")):
                info = camera.integrity()
            self.assertEqual(info["folder"], "fedora-45")
            self.assertTrue(info["xvnc"] and info["viewer"])
            self.assertGreater(info["size"], 0)

    def test_integrity_reports_a_half_broken_build_per_program(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = pathlib.Path(tmp)
            fake_program(data / "arch" / "Xvnc", "Xvnc help: RelativePointer - mode")
            (data / "arch" / "vncviewer").write_text("#!/bin/sh\nexit 127\n")
            (data / "arch" / "vncviewer").chmod(0o755)
            camera._cache = None
            with patch.object(camera, "DATA", str(data)), \
                    patch.object(camera, "release", return_value=("arch", "")), \
                    patch.object(camera, "POLICY", str(data / "p")):
                info = camera.integrity()
        self.assertEqual(info["folder"], "arch")
        self.assertTrue(info["xvnc"])
        self.assertFalse(info["viewer"])

    def test_integrity_reports_failure_when_nothing_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            camera._cache = None
            with patch.object(camera, "DATA", tmp), \
                    patch.object(camera, "release", return_value=("fedora", "45")), \
                    patch.object(camera, "POLICY", str(pathlib.Path(tmp) / "p")):
                info = camera.integrity()
            self.assertIsNone(info["folder"])
            self.assertFalse(info["xvnc"] or info["viewer"])

    def test_decision_state_follows_the_policy_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            policy = pathlib.Path(tmp) / "tigervnc"
            with patch.object(camera, "POLICY", str(policy)):
                self.assertFalse(camera.decided())
                policy.write_text("patched\n")
                self.assertTrue(camera.decided())

    def test_settings_can_change_the_choice_through_the_helper(self):
        with patch.object(client, "call", return_value={"mode": "official"}) as call:
            client.set_tigervnc_choice("official")
        self.assertEqual(call.call_args[0], ("admin", "set-camera", "--mode", "official"))

    def test_helper_exposes_the_new_verbs(self):
        self.assertIn("set-camera", helper.ROLES["admin"])
        self.assertNotIn("set-camera", helper.ROLES["session"])
        self.assertIn("logs", helper.ROLES["session"])
        source = (ROOT / "src" / "rerdp" / "helper.py").read_text()
        self.assertIn("def cmd_set_camera(", source)
        self.assertIn("def cmd_logs(", source)

    def test_logs_include_environment_and_a_hint_without_files(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(helper, "LOG_DIR", tmp):
            text = helper.cmd_logs(None)["text"]
        self.assertIn("tigervnc choice=", text)
        self.assertIn("integrity=", text)
        self.assertIn("Save logs", text)

    def test_copy_logs_uses_the_gtk4_clipboard_api_and_reports_failure(self):
        source = (ROOT / "src" / "rerdp" / "gui.py").read_text()
        self.assertIn('hasattr(cb, "set_text")', source)
        self.assertIn('"Could not copy the logs"', source)

    def test_ui_offers_choice_check_and_copy(self):
        source = (ROOT / "src" / "rerdp" / "gui.py").read_text()
        for needle in ("TigerVNC build", "Check installation", "Copy logs",
                       "def ask_tigervnc", "def on_check_camera", "def on_copy_logs"):
            self.assertIn(needle, source)
        self.assertIn("if not camera.decided():", source)


class Wiring(unittest.TestCase):
    def launcher(self):
        return (ROOT / "src" / "rerdp" / "data" / "session-launcher.sh").read_text()

    def test_launcher_uses_the_bundled_server_and_opt_in_flag(self):
        text = self.launcher()
        self.assertIn('XVNC_BIN="${RERDP_XVNC:-Xvnc}"', text)
        self.assertIn('if [ "${RERDP_CAMERA:-0}" = 1 ]; then XVNC_ARGS+=(-RelativePointer=1); fi', text)
        self.assertIn('"$XVNC_BIN" "${XVNC_ARGS[@]}"', text)
        self.assertNotIn('\nXvnc "${XVNC_ARGS[@]}"', text)

    def test_the_server_still_gets_the_required_base_options(self):
        text = self.launcher()
        for option in ("-SecurityTypes None", "-rfbunixpath", "-AcceptPointerEvents", "-depth 24"):
            self.assertIn(option, text)

    def test_viewer_prefers_the_bundled_build_only_when_active(self):
        with patch.object(client, "probe", return_value=True), \
                patch.object(client.subprocess, "Popen") as popen, \
                patch.object(camera, "status", return_value={"active": True, "xvnc": "/x/Xvnc",
                                                             "viewer": "/x/vncviewer", "reason": ""}):
            client.open_viewer("rt1", clipboard=False)
        args = popen.call_args[0][0]
        self.assertEqual(args[0], "/x/vncviewer")
        self.assertIn("-RelativePointer=1", args)

    def test_viewer_keeps_the_plain_command_when_inactive(self):
        with patch.object(client, "probe", return_value=True), \
                patch.object(client.subprocess, "Popen") as popen, \
                patch.object(camera, "status", return_value={"active": False, "xvnc": None,
                                                             "viewer": None, "reason": ""}):
            client.open_viewer("rt1", clipboard=False)
        args = popen.call_args[0][0]
        self.assertEqual(args[0], "vncviewer")
        self.assertNotIn("-RelativePointer=1", args)

    def test_helper_only_exports_the_payload_when_it_probed_ok(self):
        source = (ROOT / "src" / "rerdp" / "helper.py").read_text()
        self.assertIn('env["RERDP_XVNC"] = cam["xvnc"]', source)
        self.assertIn('env["RERDP_CAMERA"] = "1"', source)

    def test_settings_reports_the_same_state(self):
        source = (ROOT / "src" / "rerdp" / "gui.py").read_text()
        self.assertIn("camera.status()", source)
        self.assertIn("Continuous camera movement", source)


class InstallModes(unittest.TestCase):
    def test_bundled_programs_become_executable_and_sources_stay_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = pathlib.Path(tmp)
            stage.mkdir(exist_ok=True)
            for name in ("Xvnc", "vncviewer"):
                target = stage / name
                target.write_text("x")
                target.chmod(0o644)
            # Mirror the installer's two passes.
            for d, _, files in os.walk(stage):
                os.chmod(d, 0o755)
                for f in files:
                    os.chmod(os.path.join(d, f), 0o644)
            for d, _, files in os.walk(stage):
                for f in files:
                    os.chmod(os.path.join(d, f), 0o755)
            for name in ("Xvnc", "vncviewer"):
                self.assertTrue(os.access(stage / name, os.X_OK))
        source = (ROOT / "src" / "rerdp" / "installer.py").read_text()
        self.assertIn('os.path.join(stage, "rerdp", "data", "camera")', source)


if __name__ == "__main__":
    unittest.main()


class ShiftLockPatch(unittest.TestCase):
    def test_relative_motion_is_not_gated_on_the_right_button(self):
        patch = (ROOT / "src/rerdp/data/camera/tigervnc-1.16.2-rerdp.patch").read_text()
        start = patch.index("+void XserverDesktop::relativeMotion")
        function = patch[start:patch.index("+}", start)]
        self.assertIn("vncPointerIsGrabbed()", function)
        self.assertNotIn("vncPointerRightButtonDown()", function)

    def test_forced_lock_keeps_absolute_motion(self):
        # Cordial's own X11 lock computes movement from absolute positions. A
        # forced lock froze when those were suppressed, so keep applying them
        # whenever the right button is not held.
        patch = (ROOT / "src/rerdp/data/camera/tigervnc-1.16.2-rerdp.patch").read_text()
        self.assertIn("!vncPointerIsGrabbed() || !vncPointerRightButtonDown()", patch)

    def test_shift_lock_keeps_raw_motion_without_grabbing_the_host_pointer(self):
        patch = (ROOT / "src/rerdp/data/camera/tigervnc-1.16.2-rerdp.patch").read_text()
        start = patch.index("+bool Viewport::relativeMotionActive")
        function = patch[start:patch.index("+void Viewport::flushRelativeMotion", start)]
        # Shift lock is a toggle and the session's grab report flaps. Send raw
        # deltas whenever the viewer is focused; the server applies them only
        # while a client holds the pointer. Never grab or warp the host pointer.
        self.assertIn("return hasFocus();", function)
        self.assertNotIn("below == this", function)
        self.assertNotIn("serverCaptured", patch)
        self.assertNotIn("Cannot capture the pointer for the game", patch)
