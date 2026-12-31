"""Cordial launch retry after a startup crash."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from rerdp import cordial_launch  # noqa: E402


class Retry(unittest.TestCase):
    def run_launch(self, waits, mode="auto"):
        children = []
        for code in waits:
            child = Mock()
            child.wait.return_value = code
            child.poll.return_value = None
            children.append(child)
        claim = {"token": "t", "target": "/tmp/view"}
        patches = [
            patch.object(cordial_launch.os.path, "exists", return_value=True),
            patch.object(cordial_launch.subprocess, "run", return_value=Mock(returncode=0)),
            patch.object(cordial_launch, "flatpak_config_path", return_value="/tmp/cfg"),
            patch.object(cordial_launch, "configure_pointer_acceleration"),
            patch.object(cordial_launch.time, "monotonic", side_effect=[0, 1, 2, 3]),
            patch("rerdp.client.profile_catalog",
                  return_value={"profiles": [{"name": "main", "busy": False}]}),
            patch("rerdp.client.profile_claim", return_value=claim),
            patch("rerdp.client.profile_release"),
            patch("rerdp.cordial_compat.select_profile"),
            patch("rerdp.cordial_compat.ensure_user_shim"),
            patch("rerdp.cordial_compat.retag_windows"),
            patch("rerdp.cordial_compat.restore_windows"),
            patch("rerdp.cordial_compat.current_session_name", return_value="bot"),
            patch("rerdp.cordial_profiles.render_mode", return_value=mode),
            patch.object(cordial_launch.subprocess, "Popen", side_effect=children),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return cordial_launch.launch_profile("main"), children

    def test_crash_at_startup_retries_once_with_software_vulkan(self):
        code, children = self.run_launch([-11, 0])
        self.assertEqual(code, 0)
        popen = cordial_launch.subprocess.Popen
        self.assertEqual(popen.call_count, 2)
        self.assertNotIn("VK_LOADER_DRIVERS_SELECT", popen.call_args_list[0].kwargs["env"])
        self.assertEqual(popen.call_args_list[1].kwargs["env"]["VK_LOADER_DRIVERS_SELECT"],
                         "lvp_icd.x86_64.json")

    def test_nvidia_library_is_loaded_only_when_the_option_is_on(self):
        for path in (None, "/x/rerdp-fast-present.so"):
            with self.subTest(path=path), patch.object(cordial_launch, "nvidia_fast_present", return_value=path):
                self.run_launch([0])
                command = cordial_launch.subprocess.Popen.call_args.args[0]
            self.assertEqual([a for a in command if "LD_PRELOAD" in a],
                             [f"--env=LD_PRELOAD={path}"] if path else [])

    def test_nvidia_library_needs_the_marker_and_the_driver(self):
        source = Path(cordial_launch.__file__).with_name("data") / "nvidia" / "fast-present.so"
        for present, expected in (({"nvidia-fast-present", "nvidiactl"}, True), ({"nvidiactl"}, False),
                                  ({"nvidia-fast-present"}, False)):
            with self.subTest(present=present), tempfile.TemporaryDirectory() as home, \
                    patch.object(cordial_launch.os.path, "exists", side_effect=lambda p: Path(p).name in present), \
                    patch.object(cordial_launch.os, "uname", return_value=Mock(machine="x86_64")):
                found = cordial_launch.nvidia_fast_present("app.Id", home)
                self.assertEqual(bool(found), expected)
                if expected:
                    self.assertEqual(Path(found).read_bytes(), source.read_bytes())
                    self.assertIn("/.var/app/app.Id/data/", found)

    def test_sober_apk_is_used_when_cordial_has_no_build(self):
        with tempfile.TemporaryDirectory() as home:
            apk = Path(home) / ".var/app/org.vinegarhq.Sober/data/sober/packages/x86_64/com.roblox.client/base.apk"
            apk.parent.mkdir(parents=True)
            apk.write_bytes(b"apk")
            self.assertFalse(cordial_launch.has_build(home))
            self.assertEqual(cordial_launch.sober_apk(home), apk)
            build = Path(home) / ".var/app/io.github.luohoa97.Cordial/data/cordial/builds/2.749"
            build.mkdir(parents=True)
            (build / "libroblox.so").write_bytes(b"lib")
            self.assertTrue(cordial_launch.has_build(home))

    def test_build_is_found_in_either_store_layout(self):
        for relative in (".cordial/builds/2.749", ".var/app/io.github.luohoa97.Cordial/.cordial/builds/2.749",
                         ".var/app/io.github.luohoa97.Cordial/data/cordial/builds/2.749"):
            with tempfile.TemporaryDirectory() as home:
                build = Path(home) / relative
                build.mkdir(parents=True)
                (build / "base.apk").write_bytes(b"apk")
                self.assertTrue(cordial_launch.has_build(home), relative)
        with tempfile.TemporaryDirectory() as home:
            empty = Path(home) / ".cordial/builds/2.749"
            empty.mkdir(parents=True)
            self.assertFalse(cordial_launch.has_build(home))

    def test_legacy_misspelled_cordial_id_build_store_is_still_found(self):
        with tempfile.TemporaryDirectory() as home:
            build = Path(home) / ".var/app/io.github.luohua97.Cordial/data/cordial/builds/2.749"
            build.mkdir(parents=True)
            (build / "base.apk").write_bytes(b"apk")
            self.assertTrue(cordial_launch.has_build(home))

    def test_frame_limit_flags_merge_profile_flags_and_cap_cordial(self):
        import json
        with tempfile.TemporaryDirectory() as home:
            profile_dir = Path(home, ".var/app/io.github.luohoa97.Cordial/data/cordial/profiles/main")
            profile_dir.mkdir(parents=True)
            (profile_dir / "flags.json").write_text(json.dumps({"FFlagKeepMe": True}))
            path = cordial_launch.write_frame_limit_flags("main", cordial_launch.APP_ID, "60", home)
            self.assertTrue(path)
            data = json.loads(Path(path).read_text())
            self.assertTrue(data["FFlagKeepMe"])
            self.assertEqual(data["DFIntTaskSchedulerTargetFps"], 60)
            self.assertIsNone(cordial_launch.write_frame_limit_flags(
                "main", cordial_launch.APP_ID, "default", home))

    def test_clean_exit_is_not_retried(self):
        code, _ = self.run_launch([0])
        self.assertEqual(code, 0)
        self.assertEqual(cordial_launch.subprocess.Popen.call_count, 1)

    def test_software_mode_is_used_from_the_first_launch(self):
        code, _ = self.run_launch([0], mode="software")
        self.assertEqual(code, 0)
        popen = cordial_launch.subprocess.Popen
        self.assertEqual(popen.call_count, 1)
        self.assertEqual(popen.call_args_list[0].kwargs["env"]["VK_LOADER_DRIVERS_SELECT"],
                         "lvp_icd.x86_64.json")

    def test_hardware_mode_never_retries(self):
        code, _ = self.run_launch([-11], mode="hardware")
        self.assertEqual(code, -11)
        self.assertEqual(cordial_launch.subprocess.Popen.call_count, 1)

    def test_cordial_output_goes_to_session_log_when_available(self):
        handle = Mock()
        with patch.object(cordial_launch, "_cordial_log_handle", return_value=handle):
            code, _ = self.run_launch([0])
        self.assertEqual(code, 0)
        self.assertIs(cordial_launch.subprocess.Popen.call_args.kwargs["stdout"], handle)
        self.assertIs(cordial_launch.subprocess.Popen.call_args.kwargs["stderr"], handle)


if __name__ == "__main__":
    unittest.main()
