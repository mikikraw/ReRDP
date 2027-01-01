"""No game launches, real Flatpak operations, or window changes in these tests."""
import importlib.util
import os
from pathlib import Path
import shlex
import unittest
from unittest.mock import patch

from click_harness import TemporaryDisplay, available

spec = importlib.util.spec_from_file_location(
    "revo_mask", Path(__file__).resolve().parents[1] / "tools/cordial-as-sober/revo-mask.py")
mask = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mask)


class RevoMask(unittest.TestCase):
    def test_explicit_launch_preserves_spawn_environment_and_link(self):
        url = "roblox://placeId=123&gameInstanceId=test"
        args, op = mask.redirect(
            ["--host", "--env=DISPLAY=:0", "env", "USER=test", "/usr/bin/flatpak",
             "run", "--system", "--command=sober", mask.SOBER, url], "main")
        self.assertEqual(op, "run")
        self.assertEqual(args, [
            "--host", "--env=DISPLAY=:0", "env", "USER=test", "/usr/bin/flatpak",
            "run", "--system", "--socket=x11", "--nosocket=wayland", "--env=CORDIAL_X11=1", mask.CORDIAL,
            "--profile", "main", "--play", url])

    def test_literal_shell_command_is_quoted_without_losing_link(self):
        url = "roblox://placeId=123&gameInstanceId=test"
        args, op = mask.redirect(["--host", "sh", "-c",
                                  shlex.join(["flatpak", "run", mask.SOBER, url])], "main")
        self.assertEqual(op, "run")
        self.assertIn(mask.CORDIAL, shlex.split(args[-1]))
        self.assertEqual(shlex.split(args[-1])[-1], url)

    def test_unknown_sober_requests_fail_closed(self):
        for args in (["--host", "sh", "-c", f"flatpak run {mask.SOBER}; true"],
                     ["--host", "flatpak", "update", mask.SOBER],
                     ["--host", "flatpak", "run", mask.SOBER, "--unknown"],
                     ["--host", "another-program", mask.SOBER]):
            with self.subTest(args=args), self.assertRaises(ValueError):
                mask.redirect(args, "main")

    def test_other_apps_and_commands_pass_through(self):
        for args in (["--host", "flatpak", "run", "org.example.App"],
                     ["--host", "env", "DISPLAY=:0", "xdotool", "getmouselocation"]):
            self.assertEqual(mask.redirect(args, "main"), (args, ""))

    def test_info_and_process_table(self):
        self.assertEqual(mask.redirect(["--host", "flatpak", "info", mask.SOBER], "main"),
                         (["--host", "flatpak", "info", mask.CORDIAL], "info"))
        args = ["--host", "flatpak", "ps", "--columns=pid,application"]
        self.assertEqual(mask.redirect(args, "main"), (args, "table"))

    def test_kill_selects_only_profile_and_application_ancestry(self):
        instances = [("one", 10, mask.CORDIAL), ("two", 20, mask.CORDIAL),
                     ("three", 30, mask.SOBER)]
        processes = {10: (1, ["bwrap"]), 11: (10, ["cordial-shell", "--profile", "main", "--play"]),
                     20: (1, ["bwrap"]), 21: (20, ["cordial-run", "--profile", "default"]),
                     30: (1, ["bwrap"]), 31: (30, ["cordial-run", "--profile", "main"]),
                     40: (41, ["cordial-run", "--profile", "main"]), 41: (40, ["cycle"])}
        self.assertEqual(mask.matching_instances(instances, processes, "main"), ["one"])
        self.assertEqual(mask.matching_instances(instances, processes, "absent"), [])
        args, op = mask.redirect(["--host", "flatpak", "kill", mask.SOBER], "main")
        self.assertEqual(op, "kill")
        self.assertEqual(args[-2:], ["--kill-profile", "main"])

    def test_window_profile_match_does_not_use_titles_or_substrings(self):
        self.assertTrue(mask.profile_process(["cordial-run", "--profile=main"], "main"))
        self.assertFalse(mask.profile_process(["other-app", "--profile", "main"], "main"))
        self.assertFalse(mask.profile_process(["cordial-run", "--profile", "main2"], "main"))

    def test_trace_shape_hides_environment_and_join_ticket_values(self):
        shape = mask.request_shape(["--host", "--env=SECRET=private", "flatpak", "run",
                                    mask.SOBER, "roblox://ticket=private"])
        self.assertNotIn("private", str(shape))
        self.assertNotIn("ticket", str(shape))

    @unittest.skipUnless(available() and mask.find_library("XRes"), "needs isolated X11 and libXRes")
    def test_xres_owner_without_net_wm_pid(self):
        with TemporaryDisplay() as display, display.target() as target:
            with patch.dict(os.environ, {"DISPLAY": display.name}):
                self.assertEqual(mask.window_pid(str(target.window)), str(os.getpid()))
