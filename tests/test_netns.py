"""Session socket probing and the handshake fallback."""
import pathlib
import sys
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rerdp import client  # noqa: E402


class Probe(unittest.TestCase):
    def test_opening_a_session_can_use_the_handshake_fallback(self):
        self.assertTrue(hasattr(client, "probe_rfb"))
        with patch.object(client, "probe", return_value=False), \
                patch.object(client, "probe_rfb", return_value=True) as rfb, \
                patch.object(client.camera, "status", return_value={"active": False}), \
                patch.object(client.subprocess, "Popen") as popen:
            client.open_viewer("rerdp1", clipboard=False)
        self.assertTrue(rfb.called)
        self.assertTrue(popen.called)


if __name__ == "__main__":
    unittest.main()
