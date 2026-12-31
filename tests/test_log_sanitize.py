"""Finding #9: logged values cannot forge a second helper-log line."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from rerdp import helper


class LogSanitize(unittest.TestCase):
    def test_summary_values_cannot_forge_a_line(self):
        a = SimpleNamespace(verb="create", user="rerdp1\nFAKE ENTRY", name="N\r2",
                            desktop=None, profile="p\x1b[31mX", action=None, archive=None)
        summary = helper._summary(a)
        for bad in ("\n", "\r", "\x1b"):
            self.assertNotIn(bad, summary)
        self.assertIn("rerdp1 FAKE ENTRY", summary)      # kept as one token, newline neutralised

    def test_scrub_strips_c1_and_osc_but_keeps_unicode(self):
        self.assertNotIn("\x9b", helper._scrub("a\x9b31mb"))              # 8-bit CSI
        self.assertNotIn("\x85", helper._scrub("a\x85b"))                 # C1 (NEL)
        self.assertEqual(helper._scrub("a\x1b]0;title\x07b"), "ab")       # OSC + BEL removed
        self.assertEqual(helper._scrub("a\x1b]0;x\x1b\\b"), "ab")         # OSC + ST removed
        self.assertEqual(helper._scrub("naïve 中文 café"), "naïve 中文 café")  # printable kept

    def test_hlog_writes_exactly_one_line(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.object(helper, "LOG_DIR", d), \
                    patch.object(helper, "LOGGING", True), \
                    patch.object(helper, "caller_uid", return_value=1000), \
                    patch.object(helper, "run", return_value=None):
                helper.hlog("start user=evil\ninjected error: boom\x1b[31m\x07\x7f")
            content = Path(d, "helper.log").read_text()
        self.assertEqual(content.count("\n"), 1)         # trailing newline only; no forged line
        for bad in ("\x1b", "\x07", "\x7f", "\r"):
            self.assertNotIn(bad, content)


if __name__ == "__main__":
    unittest.main()
