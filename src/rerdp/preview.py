"""One frame from a session's VNC server, for the window previews.

Speaks just enough RFB: version handshake, no security (the server uses
-SecurityTypes None), SetPixelFormat to R,G,B,X in memory order, SetEncodings
raw only, one full-screen update, then close. Reading a full frame at 1366x768
is about 4 MB over a unix socket, which is cheap enough to do on demand.
"""
import socket
import struct

RAW = 0
VERSION = b"RFB 003.008\n"
MAX_PIXELS = 16 * 1024 * 1024
MAX_TEXT = 1024 * 1024


class Frame:
    """A grabbed frame: width, height and R8G8B8X8 bytes."""

    __slots__ = ("width", "height", "data")

    def __init__(self, width, height, data):
        self.width = width
        self.height = height
        self.data = data


def _read(sock, count):
    chunks = []
    left = count
    while left > 0:
        chunk = sock.recv(left)
        if not chunk:
            raise OSError("the VNC server closed the connection")
        chunks.append(chunk)
        left -= len(chunk)
    return b"".join(chunks)


def _security(sock):
    count = _read(sock, 1)[0]
    if count == 0:
        reason = struct.unpack(">I", _read(sock, 4))[0]
        if reason > MAX_TEXT:
            raise OSError("the VNC server sent an oversized error")
        raise OSError(_read(sock, reason).decode("utf-8", "replace"))
    offered = _read(sock, count)
    if 1 not in offered:
        raise OSError("the VNC server requires authentication")
    sock.sendall(b"\x01")
    result = struct.unpack(">I", _read(sock, 4))[0]
    if result != 0:
        raise OSError("the VNC server refused the connection")


def _skip_message(sock, kind):
    if kind == 2:                                    # Bell
        return True
    if kind == 3:                                    # ServerCutText
        _read(sock, 3)
        length = struct.unpack(">I", _read(sock, 4))[0]
        if length > MAX_TEXT:
            raise OSError("the VNC server sent oversized clipboard text")
        _read(sock, length)
        return True
    return False


def grab(path, timeout=4.0):
    """Return a Frame of the whole screen, or raise OSError."""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(path)
        if _read(sock, 12) != VERSION:
            raise OSError("the preview requires RFB 3.8")
        sock.sendall(VERSION)
        _security(sock)
        sock.sendall(b"\x01")                        # ClientInit, shared
        width, height = struct.unpack(">HH", _read(sock, 4))
        _read(sock, 16)                              # the server's pixel format
        length = struct.unpack(">I", _read(sock, 4))[0]
        if length > MAX_TEXT:
            raise OSError("the VNC server sent an oversized name")
        _read(sock, length)
        if not width or not height or width * height > MAX_PIXELS:
            raise OSError("the VNC server reported an invalid screen size")
        # 32 bpp, depth 24, little-endian, red at byte 0 -> memory order is R,G,B,X.
        sock.sendall(b"\x00\x00\x00\x00" +
                     struct.pack(">BBBBHHHBBB3x", 32, 24, 0, 1, 255, 255, 255, 0, 8, 16))
        sock.sendall(b"\x02\x00" + struct.pack(">H", 1) + struct.pack(">i", RAW))
        sock.sendall(b"\x03\x00" + struct.pack(">HHHH", 0, 0, width, height))
        for _ in range(32):
            kind = _read(sock, 1)[0]
            if kind == 0:
                break
            if not _skip_message(sock, kind):
                raise OSError(f"unexpected VNC message {kind}")
        else:
            raise OSError("too many VNC messages without a frame")
        _read(sock, 1)                               # padding
        rectangles = struct.unpack(">H", _read(sock, 2))[0]
        if not rectangles:
            raise OSError("the VNC server sent an empty update")
        frame = bytearray(width * height * 4)
        for _ in range(rectangles):
            x, y, w, h, encoding = struct.unpack(">HHHHi", _read(sock, 12))
            if encoding != RAW:
                raise OSError(f"unexpected VNC encoding {encoding}")
            if not w or not h or x + w > width or y + h > height:
                raise OSError("invalid VNC rectangle bounds")
            pixels = _read(sock, w * h * 4)
            row_bytes = w * 4
            for row in range(h):
                start = (y + row) * width * 4 + x * 4
                frame[start:start + row_bytes] = pixels[row * row_bytes:(row + 1) * row_bytes]
        return Frame(width, height, bytes(frame))
    finally:
        sock.close()
