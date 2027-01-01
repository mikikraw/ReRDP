"""Portal recovery never touches live services in tests."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from rerdp import portals, client


class PortalRecovery(unittest.TestCase):
    def test_restarts_only_callers_portals_in_order_after_final_stop(self):
        with tempfile.TemporaryDirectory() as runtime, \
                patch.object(portals, "own_runtime", return_value=runtime), \
                patch.object(client, "sessions", return_value=[]), \
                patch.object(portals.subprocess, "run", return_value=Mock(returncode=0)) as run:
            self.assertTrue(portals.recover())
            self.assertEqual([call.args[0][-1] for call in run.call_args_list],
                             ["xdg-document-portal.service", "xdg-desktop-portal.service"])
            for call in run.call_args_list:
                self.assertEqual(call.args[0][:3], ["systemctl", "--user", "restart"])
                self.assertEqual(call.kwargs["env"]["XDG_RUNTIME_DIR"], runtime)
                self.assertEqual(call.kwargs["env"]["DBUS_SESSION_BUS_ADDRESS"], "unix:path=" + runtime + "/bus")
                self.assertEqual(call.kwargs["timeout"], 10)
            self.assertFalse(portals.recover())

    def test_does_nothing_with_active_sessions_or_foreign_runtime(self):
        with patch.object(portals, "own_runtime", return_value=None), \
                patch.object(portals.subprocess, "run") as run:
            self.assertFalse(portals.recover())
        run.assert_not_called()
        with tempfile.TemporaryDirectory() as runtime, \
                patch.object(portals, "own_runtime", return_value=runtime), \
                patch.object(client, "sessions", return_value=[{"running": True}]), \
                patch.object(portals.subprocess, "run") as run:
            self.assertFalse(portals.recover())
        run.assert_not_called()

    def test_new_session_cancels_recovery(self):
        with tempfile.TemporaryDirectory() as runtime, \
                patch.object(portals, "own_runtime", return_value=runtime), \
                patch.object(client, "sessions", side_effect=[[], [{"running": True}]]), \
                patch.object(portals.subprocess, "run") as run:
            self.assertFalse(portals.recover())
        run.assert_not_called()

    def test_failure_is_nonfatal(self):
        with tempfile.TemporaryDirectory() as runtime, \
                patch.object(portals, "own_runtime", return_value=runtime), \
                patch.object(client, "sessions", return_value=[]), \
                patch.object(portals.subprocess, "run", side_effect=OSError("unavailable")):
            self.assertFalse(portals.recover())

    def test_runtime_guard_rejects_root_and_wrong_account(self):
        with patch.object(portals.os, "getuid", return_value=0):
            self.assertIsNone(portals.own_runtime())
        with patch.object(portals.os, "getuid", return_value=1234), \
                patch.dict(os.environ, {"XDG_RUNTIME_DIR": "/run/user/9999"}):
            self.assertIsNone(portals.own_runtime())


if __name__ == "__main__":
    unittest.main()
