"""The preview grabber speaks real RFB, so it is tested against a small fake server."""
import os
import pathlib
import socket
import struct
import sys
import tempfile
import threading
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rerdp import preview  # noqa: E402


def _read(conn, count):
    buf = b""
    while len(buf) < count:
        chunk = conn.recv(count - len(buf))
        if not chunk:
            raise OSError("closed")
        buf += chunk
    return buf


def serve(listener, pixels, rectangles=None, size=(2, 2)):
    conn, _ = listener.accept()
    with conn:
        conn.sendall(b"RFB 003.008\n")
        _read(conn, 12)                                  # the client's version
        conn.sendall(bytes([1, 1]))                      # one security type: None
        _read(conn, 1)
        conn.sendall(b"\x00\x00\x00\x00")                # SecurityResult ok
        _read(conn, 1)                                   # ClientInit
        conn.sendall(struct.pack(">HH", *size) + b"\x00" * 16 + struct.pack(">I", 0))
        if not all(size) or size[0] * size[1] > 16 * 1024 * 1024:
            return
        _read(conn, 20)                                  # SetPixelFormat
        header = _read(conn, 4)                          # SetEncodings
        _read(conn, struct.unpack(">H", header[2:4])[0] * 4)
        _read(conn, 10)                                  # FramebufferUpdateRequest
        rectangles = rectangles if rectangles is not None else [(0, 0, 2, 2, 0, pixels)]
        conn.sendall(b"\x00\x00" + struct.pack(">H", len(rectangles)) +
                     b"".join(struct.pack(">HHHHi", *r[:5]) + r[5] for r in rectangles))


class Grab(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = directory.name
        self.path = os.path.join(self.dir, "vnc.sock")
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(self.path)
        self.listener.listen(1)

    def tearDown(self):
        self.listener.close()

    def capture(self, rectangles=None, size=(2, 2)):
        thread = threading.Thread(target=serve, args=(self.listener, b"", rectangles, size), daemon=True)
        thread.start()
        try:
            return preview.grab(self.path, timeout=1)
        finally:
            thread.join(2)
            self.assertFalse(thread.is_alive())

    def test_a_frame_comes_back_in_rgbx_order(self):
        pixels = b"".join(bytes([r, g, b, 0]) for r, g, b in
                          [(255, 0, 0), (0, 255, 0), (0, 0, 255), (16, 32, 48)])
        thread = threading.Thread(target=serve, args=(self.listener, pixels))
        thread.start()
        frame = preview.grab(self.path, timeout=5)
        thread.join(5)
        self.assertEqual((frame.width, frame.height), (2, 2))
        self.assertEqual(frame.data[:4], b"\xff\x00\x00\x00")
        self.assertEqual(frame.data[12:16], b"\x10\x20\x30\x00")
        self.assertEqual(frame.data, pixels)

    def test_multiple_raw_rectangles_are_placed_correctly(self):
        red, blue = b"\xff\0\0\0", b"\0\0\xff\0"
        frame = self.capture([(0, 0, 1, 2, 0, red * 2), (1, 0, 1, 2, 0, blue * 2)])
        self.assertEqual(frame.data, (red + blue) * 2)

    def test_rejects_unrequested_encoding(self):
        with self.assertRaisesRegex(OSError, "encoding"):
            self.capture([(0, 0, 2, 2, 5, b"\0" * 16)])

    def test_rejects_out_of_bounds_rectangle(self):
        with self.assertRaisesRegex(OSError, "rectangle"):
            self.capture([(1, 0, 2, 2, 0, b"\0" * 16)])

    def test_rejects_empty_or_huge_screen(self):
        for size in ((0, 2), (65535, 65535)):
            with self.subTest(size=size), self.assertRaises(OSError):
                self.capture(size=size)

    def test_a_missing_socket_is_an_error(self):
        with self.assertRaises(OSError):
            preview.grab(os.path.join(self.dir, "nope.sock"), timeout=1)


if __name__ == "__main__":
    unittest.main()
