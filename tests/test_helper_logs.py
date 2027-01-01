"""Finding #3: cmd_logs is scoped to the caller and reads log files safely.

No root, no system changes: caller_uid / Registry / camera are mocked, and the
safe-tail helper is exercised directly on temp files.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from rerdp import helper


class SafeTail(unittest.TestCase):
    def _file(self, d, name, data):
        p = os.path.join(d, name)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def test_small_regular_file_is_returned_whole(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._file(d, "a.log", b"hello world\n")
            self.assertEqual(helper._tail_regular(p, 20000), "hello world\n")

    def test_short_multiline_file_keeps_its_first_line(self):
        # size <= limit must NOT drop line 1 (the partial-first-line trim is only for tails).
        with tempfile.TemporaryDirectory() as d:
            p = self._file(d, "a.log", b"line1\nline2\nline3\n")
            self.assertEqual(helper._tail_regular(p, 20000), "line1\nline2\nline3\n")

    def test_large_file_is_tailed_to_the_limit(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._file(d, "a.log", b"X" * 50000 + b"\nTAILMARK\n")
            out = helper._tail_regular(p, 100)
            self.assertLessEqual(len(out.encode()), 100)
            self.assertIn("TAILMARK", out)

    def test_multibyte_utf8_boundary_does_not_raise(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._file(d, "a.log", "é".encode() * 10000)   # 2 bytes each
            out = helper._tail_regular(p, 101)                  # odd cut, mid-character
            self.assertIsInstance(out, str)

    def test_symlink_is_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            secret = self._file(d, "secret", b"SECRET\n")
            link = os.path.join(d, "a.log")
            os.symlink(secret, link)
            self.assertIsNone(helper._tail_regular(link, 20000))

    def test_fifo_is_skipped_without_hanging(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.log")
            os.mkfifo(p)
            self.assertIsNone(helper._tail_regular(p, 20000))


class LogsScoping(unittest.TestCase):
    def test_caller_only_reads_their_own_sessions(self):
        with tempfile.TemporaryDirectory() as d:
            for user in ("ra", "rb", "rc"):
                os.makedirs(os.path.join(d, user))
                with open(os.path.join(d, user, "session.log"), "w") as f:
                    f.write(f"{user}-secret\n")
            registry = [{"username": "ra", "owner": 1000},
                        {"username": "rb", "owner": 1001},     # another user
                        {"username": "rc", "owner": None}]     # legacy unowned
            with patch.object(helper, "LOG_DIR", d), \
                    patch.object(helper, "caller_uid", return_value=1000), \
                    patch.object(helper.Registry, "load", return_value=registry), \
                    patch.object(helper.camera, "preference", return_value="patched"), \
                    patch.object(helper.camera, "integrity", return_value={}):
                text = helper.cmd_logs(None)["text"]
            self.assertIn("ra-secret", text)        # own session
            self.assertNotIn("rb-secret", text)     # another user's session: never shown
            self.assertIn("rc-secret", text)        # unowned/claimable: visible, like client.sessions()

    def test_unknown_caller_returns_no_session_logs(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "ra"))
            with open(os.path.join(d, "ra", "session.log"), "w") as f:
                f.write("ra-secret\n")
            registry = [{"username": "ra", "owner": 1000}]
            with patch.object(helper, "LOG_DIR", d), \
                    patch.object(helper, "caller_uid", side_effect=helper.HelperError("no caller")), \
                    patch.object(helper.Registry, "load", return_value=registry), \
                    patch.object(helper.camera, "preference", return_value="patched"), \
                    patch.object(helper.camera, "integrity", return_value={}):
                text = helper.cmd_logs(None)["text"]
            self.assertNotIn("ra-secret", text)
            self.assertIn("Save logs", text)


if __name__ == "__main__":
    unittest.main()
