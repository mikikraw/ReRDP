"""Finding #6: set-camera writes the system-wide /etc/rerdp/tigervnc, so the
password-free session entry point must not reach it; the admin entry point may.

No root: os.geteuid and installer.set_tigervnc_choice are mocked.
"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from rerdp import helper


class SetCameraRole(unittest.TestCase):
    def test_session_role_cannot_write_the_system_tigervnc_choice(self):
        with patch.object(helper.os, "geteuid", return_value=0), \
                patch.object(helper.installer, "set_tigervnc_choice") as setc:
            rc = helper.main(["set-camera", "--mode", "official"], role="session")
        self.assertEqual(rc, 1)                  # refused: not available through this entry point
        setc.assert_not_called()

    def test_admin_role_is_allowed_to_set_the_choice(self):
        with patch.object(helper.os, "geteuid", return_value=0), \
                patch.object(helper.installer, "set_tigervnc_choice") as setc:
            rc = helper.main(["set-camera", "--mode", "official"], role="admin")
        self.assertEqual(rc, 0)
        setc.assert_called_once_with(False)      # "official" -> patched=False


if __name__ == "__main__":
    unittest.main()
