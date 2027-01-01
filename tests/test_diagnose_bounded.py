"""Read-only audit §C: cmd_diagnose must bound how much of revo.log it reads, so a
session account cannot grow its own revo.log to OOM the root helper. No root: the
helper's dependencies are mocked; only the log-read path is exercised.
"""
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from rerdp import helper


class DiagnoseBounded(unittest.TestCase):
    def test_revo_log_read_is_capped(self):
        with tempfile.TemporaryDirectory() as d:
            logbase = os.path.join(d, "log")
            home = os.path.join(d, "home")
            os.makedirs(os.path.join(logbase, "ra"))
            os.makedirs(home)
            with open(os.path.join(logbase, "ra", "revo.log"), "wb") as f:
                f.write(b"[00:00] Macro line\n" * 250_000)      # ~4.7 MB
            captured = {}

            def fake_recent(text, limit=6):
                captured["len"] = len(text)
                return []

            pw = types.SimpleNamespace(pw_dir=home, pw_name="ra", pw_uid=os.getuid())
            done = types.SimpleNamespace(returncode=1)
            with patch.object(helper, "LOG_DIR", logbase), \
                    patch.object(helper, "Registry"), \
                    patch.object(helper, "managed",
                                 return_value=({"owner": os.getuid(), "username": "ra", "name": "A"}, pw)), \
                    patch.object(helper, "caller_uid", return_value=os.getuid()), \
                    patch.object(helper, "has_xvnc", return_value=False), \
                    patch.object(helper, "probe", return_value=False), \
                    patch.object(helper.subprocess, "run", return_value=done), \
                    patch("rerdp.diagnose.recent_revo", side_effect=fake_recent), \
                    patch("rerdp.diagnose.analyze", return_value=[]):
                result = helper.cmd_diagnose(types.SimpleNamespace(user="ra"))
        self.assertIn("issues", result)
        self.assertLessEqual(captured["len"], 120_000)           # not the whole 4.7 MB


if __name__ == "__main__":
    unittest.main()
