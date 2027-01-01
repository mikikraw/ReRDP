"""Best-effort caller-only recovery for stale Flatpak portals after session teardown."""
import fcntl
import os
import stat
import subprocess
import sys
import time


def own_runtime():
    uid = os.getuid()
    runtime = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{uid}")
    if uid == 0 or runtime != f"/run/user/{uid}":
        return None
    try:
        directory, bus = os.stat(runtime), os.stat(runtime + "/bus")
        if directory.st_uid == uid and bus.st_uid == uid and stat.S_ISSOCK(bus.st_mode):
            return runtime
    except OSError:
        pass
    return None


def recover():
    """Apply the reported workaround only after all of this caller's sessions stop."""
    from . import client
    runtime = own_runtime()
    if not runtime:
        return False
    try:
        if any(s["running"] for s in client.sessions()):
            return False
        path = runtime + "/rerdp-portal-recovery.lock"
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "r+") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            try:
                previous = float(lock.read() or "0")
            except ValueError:
                previous = 0
            now = time.monotonic()
            if 0 <= now - previous < 15:
                return False
            lock.seek(0)
            lock.truncate()
            lock.write(str(now))
            lock.flush()
            env = dict(os.environ, XDG_RUNTIME_DIR=runtime, DBUS_SESSION_BUS_ADDRESS="unix:path=" + runtime + "/bus")
            success = True
            for unit in ("xdg-document-portal.service", "xdg-desktop-portal.service"):
                if any(s["running"] for s in client.sessions()):
                    return False
                result = subprocess.run(["systemctl", "--user", "restart", unit], env=env,
                                        capture_output=True, timeout=10)
                success = result.returncode == 0 and success
            return success
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False


def schedule_recovery():
    """Detach bounded recovery so closing the GUI cannot interrupt it."""
    if not own_runtime():
        return
    from . import client
    try:
        if any(s["running"] for s in client.sessions()):
            return
        code = ("import sys; sys.path.insert(0, sys.argv[1]); "
                "from rerdp.portals import recover; recover()")
        subprocess.Popen([sys.executable, "-I", "-c", code, os.path.dirname(os.path.dirname(__file__))],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, close_fds=True)
    except (OSError, ValueError):
        pass
