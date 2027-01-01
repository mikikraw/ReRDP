"""Real WM decoration checks on disposable Xvfb; no installed apps are launched."""
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from click_harness import TemporaryDisplay, available
from test_sober_window import load_policy

POLICY = Path(__file__).resolve().parents[1] / "src/rerdp/data/sober-window.py"


@unittest.skipUnless(available() and shutil.which("xfwm4") and shutil.which("dbus-run-session"),
                     "needs Xvfb, xdotool, xdpyinfo, xfwm4 and dbus-run-session")
class TitlebarX11(unittest.TestCase):
    def setUp(self):
        self.display = self.enterContext(TemporaryDisplay())
        self.home = self.enterContext(tempfile.TemporaryDirectory(prefix="rerdp-titlebar-"))
        self.env = self.display.isolated_env(self.home)
        self.policy = load_policy()
        with patch.dict(os.environ, {"DISPLAY": self.display.name}):
            self.x11 = self.policy.X11()
        self.addCleanup(self.x11.close)
        for name in ("_NET_FRAME_EXTENTS", "_NET_SUPPORTING_WM_CHECK", "CARDINAL"):
            self.x11.atoms[name] = self.x11.lib.XInternAtom(
                self.x11.display, name.encode(), False)
        self.spawn(["dbus-run-session", "--", "xfwm4", "--compositor=off"])
        self.wait_for(lambda: self.x11.property(
            self.x11.root, "_NET_SUPPORTING_WM_CHECK", "WINDOW", 32))

    def spawn(self, command):
        process = subprocess.Popen(command, env=self.env, start_new_session=True,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.stop, process)
        return process

    @staticmethod
    def stop(process):
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=5)

    def wait_for(self, condition):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            value = condition()
            if value:
                return value
            time.sleep(0.03)
        self.fail("the isolated X11 window state did not settle")

    def window(self, instance, app_class):
        target = self.display.target()
        self.addCleanup(target.close)
        self.set_class(target, instance, app_class)
        self.wait_for(lambda: self.extents(target) and self.extents(target)[2] > 0)
        return target

    @staticmethod
    def set_class(target, instance, app_class):
        target.xdotool("set_window", "--classname", instance, "--class", app_class, target.window)

    def extents(self, target):
        return self.x11.property(target.window, "_NET_FRAME_EXTENTS", "CARDINAL", 32)

    def assert_hidden(self, target):
        self.wait_for(lambda: self.extents(target) == [0, 0, 0, 0])
        self.assertEqual(self.x11.property(
            target.window, "_MOTIF_WM_HINTS", "_MOTIF_WM_HINTS", 32), [2, 0, 0, 0, 0])

    def test_existing_late_class_new_and_reopened_windows_lose_only_managed_frames(self):
        sober = self.window("sober", "Sober")
        cordial = self.window("Cordial", "Cordial")
        unrelated = self.window("sober-notes", "Editor")
        late = self.window("pending", "Pending")
        watcher = self.spawn([sys.executable, "-I", str(POLICY)])
        self.assert_hidden(sober)
        self.assert_hidden(cordial)
        self.assertGreater(self.extents(unrelated)[2], 0)

        self.set_class(late, "Cordial", "Cordial")
        self.assert_hidden(late)
        sober.close()
        reopened = self.display.target()
        self.addCleanup(reopened.close)
        self.set_class(reopened, "sober", "Sober")
        self.assert_hidden(reopened)
        self.assertGreater(self.extents(unrelated)[2], 0)
        self.assertIsNone(watcher.poll())


if __name__ == "__main__":
    unittest.main()
