"""Regression: the 30 s health probe must not get the session socket blacklisted by Xvnc.

Symptom (Beta 2): after a few minutes, hiding the window and pressing Show failed silently; vncviewer printed
"Authentication failed: Too many security failures" because the probe connected and hung up without logging in.
"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from rerdp.registry import probe_rfb


def viewer_like(path):
    """Full handshake like vncviewer (security None). 'ok' or the refusal text."""
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(3)
    try:
        s.connect(path)
        s.recv(12)
        s.sendall(b"RFB 003.008\n")
        n = s.recv(1)
        if not n or n[0] == 0:
            return "refused: " + s.recv(200).decode("latin1", "replace")
        s.recv(n[0])
        s.sendall(b"\x01")
        return "ok" if s.recv(4) == bytes(4) else "bad result"
    finally:
        s.close()


@unittest.skipUnless(shutil.which("Xvnc"), "Xvnc not installed")
class ProbeDoesNotBlacklist(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.sock = os.path.join(self.dir, "vnc.sock")
        self.xvnc = subprocess.Popen(
            ["Xvnc", ":79", "-rfbunixpath", self.sock, "-rfbport", "-1", "-SecurityTypes", "None",
             "-geometry", "320x200"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            if os.path.exists(self.sock):
                break
            time.sleep(0.1)
        time.sleep(0.5)

    def tearDown(self):
        self.xvnc.terminate()
        self.xvnc.wait()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_many_probes_leave_the_socket_usable(self):
        for _ in range(30):
            self.assertTrue(probe_rfb(self.sock, timeout=2))
        self.assertEqual(viewer_like(self.sock), "ok")

    def test_probe_reports_a_dead_socket(self):
        self.assertFalse(probe_rfb(os.path.join(self.dir, "missing.sock"), timeout=1))


class LauncherDisablesBlacklist(unittest.TestCase):
    def test_launcher_passes_useblacklist_off_when_supported(self):
        path = os.path.join(os.path.dirname(__file__), "..", "src", "rerdp", "data", "session-launcher.sh")
        text = open(path).read()
        self.assertIn("UseBlacklist", text)
        self.assertIn("-UseBlacklist=0", text)


if __name__ == "__main__":
    unittest.main()
