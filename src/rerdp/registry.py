"""Session registry (JSON, root-written, world-readable) and the unprivileged running-probe."""
import contextlib
import fcntl
import json
import os
import socket


class Registry:
    def __init__(self, state_dir="/var/lib/rerdp"):
        self.dir = state_dir
        self.path = os.path.join(state_dir, "sessions.json")

    def load(self):
        try:
            with open(self.path) as f:
                return list(json.load(f).get("sessions", []))
        except FileNotFoundError:
            return []

    @contextlib.contextmanager
    def locked(self):
        os.makedirs(self.dir, mode=0o755, exist_ok=True)
        with open(os.path.join(self.dir, ".lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield self
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def save(self, sessions):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"version": 1, "sessions": sessions}, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, self.path)


def listening():
    """Paths of all listening Unix sockets. Reads /proc/net/unix once, so it never connects
    (a connection would show up in the VNC server's log every time)."""
    out = set()
    try:
        with open("/proc/net/unix") as f:
            for line in f:
                p = line.split()
                if len(p) >= 8 and p[5] == "01" and int(p[3], 16) & 0x10000:
                    out.add(p[7])
    except (OSError, ValueError):
        pass
    return out


def probe(path):
    """True if a process is listening on this Unix socket. For many sockets, call listening() once instead."""
    return path in listening()


def probe_rfb(path, timeout=2.0):
    """True if something answers like a VNC server on this Unix socket and lets a client in.

    It finishes the RFB security handshake (security type None) and then hangs up. A client that disconnects
    before that counts as a failed login to Xvnc, and every client of a Unix socket looks like the same host, so
    a probe that only read the version line got the whole socket blacklisted ("Too many security failures")
    and the session window could no longer be opened. Never send ClientInit here: shared or not, it is not needed.
    """
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(timeout)
    try:
        s.connect(path)
        if not _recv_exact(s, 12).startswith(b"RFB"):
            return False
        s.sendall(b"RFB 003.008\n")
        count = _recv_exact(s, 1)[0]
        if count == 0:
            return False
        if 1 not in _recv_exact(s, count):
            return False
        s.sendall(b"\x01")
        return _recv_exact(s, 4) == bytes(4)
    except (OSError, ConnectionError):
        return False
    finally:
        s.close()


def _recv_exact(s, n):
    out = b""
    while len(out) < n:
        part = s.recv(n - len(out))
        if not part:
            raise ConnectionError("closed")
        out += part
    return out
