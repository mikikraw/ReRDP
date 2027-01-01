"""Opt-in-by-availability integration with a disposable TigerVNC server."""
import os
import ctypes
from ctypes.util import find_library
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from rerdp import preview


@unittest.skipUnless(shutil.which("Xvnc") and find_library("X11"), "needs TigerVNC and libX11")
class RealRfb(unittest.TestCase):
    def test_exact_rgb_pixels_from_tigervnc_unix_socket(self):
        with tempfile.TemporaryDirectory(prefix="rerdp-preview-") as directory:
            path = os.path.join(directory, "vnc.sock")
            read_fd, write_fd = os.pipe()
            server = subprocess.Popen(
                ["Xvnc", "-displayfd", str(write_fd), "-geometry", "1366x768", "-depth", "24",
                 "-SecurityTypes", "None", "-rfbport", "-1", "-rfbunixpath", path,
                 "-rfbunixmode", "0600", "-nolisten", "tcp", "-localhost", "-ac", "-noreset"],
                pass_fds=(write_fd,), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            os.close(write_fd)
            try:
                self.assertTrue(select.select([read_fd], [], [], 10)[0], "TigerVNC did not start")
                display = os.read(read_fd, 64).decode().strip()
                self.assertTrue(display.isdigit(), "TigerVNC display allocation failed")
                xlib = ctypes.CDLL(find_library("X11"))
                for name, result, args in (
                    ("XOpenDisplay", ctypes.c_void_p, [ctypes.c_char_p]),
                    ("XDefaultRootWindow", ctypes.c_ulong, [ctypes.c_void_p]),
                    ("XSetWindowBackground", ctypes.c_int, [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong]),
                    ("XClearWindow", ctypes.c_int, [ctypes.c_void_p, ctypes.c_ulong]),
                    ("XSync", ctypes.c_int, [ctypes.c_void_p, ctypes.c_int]),
                    ("XCloseDisplay", ctypes.c_int, [ctypes.c_void_p]),
                ):
                    function = getattr(xlib, name)
                    function.restype, function.argtypes = result, args
                connection = xlib.XOpenDisplay((":" + display).encode())
                self.assertTrue(connection)
                try:
                    root = xlib.XDefaultRootWindow(connection)
                    xlib.XSetWindowBackground(connection, root, 0x2468ac)
                    xlib.XClearWindow(connection, root)
                    xlib.XSync(connection, False)
                finally:
                    xlib.XCloseDisplay(connection)
                end = time.monotonic() + 5
                while not os.path.exists(path) and time.monotonic() < end:
                    time.sleep(.02)
                for _ in range(2):
                    frame = preview.grab(path)
                    self.assertEqual((frame.width, frame.height), (1366, 768))
                    self.assertEqual(len(frame.data), 1366 * 768 * 4)
                    center = (384 * 1366 + 683) * 4
                    self.assertEqual(frame.data[center:center + 3], b"\x24\x68\xac")
            finally:
                os.close(read_fd)
                server.terminate()
                try:
                    _, errors = server.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    _, errors = server.communicate(timeout=5)
                if server.returncode not in (0, -15):
                    print(errors.decode(errors="replace")[-2000:], file=sys.stderr)
