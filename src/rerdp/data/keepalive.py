"""Keep one shared VNC client connected to this session. Runs as the session account.

Without an active shared client requesting updates, Xvnc throttles its frame clock (or pauses when
vncviewer is minimized), breaking macros inside the session. This client requests a 1×1 pixel region
each tick — enough to keep Xvnc's frame clock alive with near-zero bandwidth and no CPU cost on either
side. NoCursorUpdates (-239) prevents Xvnc routing cursor position events through this client, which
would interfere with Sober's relative-mouse / libei capture.
"""
import select
import socket
import struct
import sys
import time

_ENCODINGS = (-239, 1, 5, 0)
INTERVAL = 0.25


def _recv(s, n):
    out = b""
    while len(out) < n:
        part = s.recv(n - len(out))
        if not part:
            raise ConnectionError("closed")
        out += part
    return out


def _drain(s):
    timeout = s.gettimeout()
    s.setblocking(False)
    try:
        while True:
            chunk = s.recv(65536)
            if not chunk:
                raise ConnectionError("closed")
    except BlockingIOError:
        pass
    finally:
        s.settimeout(timeout)


def hold(s, interval=INTERVAL):
    """Connect as a shared RFB 3.8 client and keep the Xvnc frame clock alive."""
    try:
        _recv(s, 12)
        s.sendall(b"RFB 003.008\n")
        if 1 not in _recv(s, _recv(s, 1)[0]):
            return
        s.sendall(b"\x01")
        if _recv(s, 4) != bytes(4):
            return
        s.sendall(b"\x01")
        hdr = _recv(s, 24)
        name_len = struct.unpack("!I", hdr[20:24])[0]
        if name_len:
            _recv(s, name_len)
        s.sendall(struct.pack(f"!BxH{len(_ENCODINGS)}i", 2, len(_ENCODINGS), *_ENCODINGS))
        s.sendall(struct.pack("!BBHHHH", 3, 0, 0, 0, 1, 1))
        fbur_inc = struct.pack("!BBHHHH", 3, 1, 0, 0, 1, 1)
        s.settimeout(5.0)
        next_req = time.monotonic() + interval
        while True:
            remaining = max(0.0, next_req - time.monotonic())
            readable, _, _ = select.select([s], [], [], min(0.05, remaining))
            if readable:
                _drain(s)
            if time.monotonic() >= next_req:
                s.sendall(fbur_inc)
                next_req = time.monotonic() + interval
    except OSError:
        pass


def main(path):
    while True:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(30)
            try:
                s.connect(path)
            except OSError:
                return
            hold(s)
        time.sleep(1)


if __name__ == "__main__":
    main(sys.argv[1])
