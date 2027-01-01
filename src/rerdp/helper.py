#!/usr/bin/env python3
"""ReRdp privileged helper. The only code that runs as root.

Run through pkexec (production) or sudo (development). Fixed verbs only: create, start, stop,
delete, list. It never builds shell strings, validates every argument, and only touches accounts
that are in its registry AND carry the ReRdp marker AND are not the invoking user.
The password for `create` arrives on stdin and is never stored or logged.
"""
import argparse
import glob
import grp
import json
import os
import pwd
import re
import shutil
import signal
import stat
import subprocess
import sys
import time

from . import __version__, installer, loginhide, camera, requirements, paths
from . import cordial_profiles
from . import validate as V
from .registry import Registry, listening, probe, probe_rfb

STATE_DIR = "/var/lib/rerdp"
RUN_DIR = "/run/rerdp"
LOG_DIR = "/var/log/rerdp"
LOG_MAX = 2 * 1024 * 1024
LOGGING = False
ROLE = None
APP_ID_RE = re.compile(r"[a-z][a-z0-9_-]{0,15}")
MARKER = "ReRdp-managed"
MIN_UID = 1000
SYSTEMD = os.path.isdir("/run/systemd/system")
LAUNCHER_SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "session-launcher.sh")
KEEPALIVE_SRC = os.path.join(os.path.dirname(LAUNCHER_SRC), "keepalive.py")
SOBER_WINDOW_SRC = os.path.join(os.path.dirname(LAUNCHER_SRC), "sober-window.py")
NOTIFY_BLOCK_SRC = os.path.join(os.path.dirname(LAUNCHER_SRC), "notification-blocker.py")
CORDIAL_SHORTCUT_SRC = os.path.join(os.path.dirname(LAUNCHER_SRC), "cordial-shortcut.py")
CORDIAL_LAUNCH_SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cordial_launch.py")
WALLPAPER_SRC = os.path.join(os.path.dirname(LAUNCHER_SRC), "rerdp-wallpaper.png")
DESKTOP_CMD = {"mate": "mate-session", "xfce": "xfce4-session",
               "cinnamon": "cinnamon-session", "lxqt": "lxqt-session"}
DESKTOP_WM = {"mate": "marco", "xfce": "xfwm4", "cinnamon": "cinnamon"}
DESKTOP_PROCESSES = {
    "mate": {"mate-session", "marco"},
    "xfce": {"xfce4-session", "xfwm4"},
    "cinnamon": {"cinnamon-session-binary", "cinnamon"},
    "lxqt": {"lxqt-session"},
}
BASE_TOOLS = ("Xvnc", "xdpyinfo", "xauth", "mcookie", "setfacl", "dbus-run-session")
DESKTOP_READY_TIMEOUT = 75


ROLES = {"session": {"start", "stop", "list", "autostart", "set-desktop", "set-geometry", "rename", "diagnose", "viewer-log",
                     "logs"},
         # set-camera writes the system-wide /etc/rerdp/tigervnc, so it needs admin auth, not the
         # password-free session entry point (finding #6).
         "admin": {"create", "delete", "update", "rollback", "list", "set-camera"},
         "profiles": {"profile"}}


class HelperError(Exception):
    pass


def run(cmd, input=None, check=True):
    p = subprocess.run(cmd, input=input, text=True, capture_output=True, timeout=120)
    if check and p.returncode:
        raise HelperError(f"{os.path.basename(cmd[0])} failed: {(p.stderr or p.stdout).strip()[:300]}")
    return p


def _set_password(user, password, short):
    """Normal passwords go through chpasswd (PAM rules apply). Short ones, which the owner explicitly allowed,
    are hashed here and installed with chpasswd -e, which bypasses the password-quality rules."""
    if short:
        if not shutil.which("openssl"):
            raise HelperError("openssl is needed to set a short password")
        h = run(["openssl", "passwd", "-6", "-stdin"], input=password + "\n").stdout.strip()
        if not h.startswith("$6$"):
            raise HelperError("could not hash the password")
        run(["chpasswd", "-e"], input=f"{user}:{h}\n")
    else:
        run(["chpasswd"], input=f"{user}:{password}\n")



def caller_uid():
    for var in ("PKEXEC_UID", "SUDO_UID"):
        v = os.environ.get(var, "")
        if v.isdigit() and int(v) >= MIN_UID:
            try:
                pwd.getpwuid(int(v))
                return int(v)
            except KeyError:
                continue
    raise HelperError("cannot determine the invoking user (run through pkexec or sudo as a normal user)")


def _user_exists(name):
    try:
        pwd.getpwnam(name)
        return True
    except KeyError:
        return False


def _group_exists(name):
    try:
        grp.getgrnam(name)
        return True
    except KeyError:
        return False


def find_entry(reg, user):
    return next((s for s in reg.load() if s["username"] == user), None)


def managed(reg, user):
    """Return (entry, passwd) only for an account that is certainly ours; otherwise refuse."""
    user = V.username(user)
    e = find_entry(reg, user)
    if e is None:
        raise HelperError(f"'{user}' is not a ReRDP session account")
    try:
        pw = pwd.getpwnam(user)
    except KeyError:
        raise HelperError(f"account '{user}' no longer exists")
    if pw.pw_gecos != MARKER or pw.pw_uid != e["uid"] or pw.pw_uid < MIN_UID or pw.pw_uid == caller_uid():
        raise HelperError(f"refusing: '{user}' does not look like a ReRDP-created account")
    if ROLE == "session" and e.get("owner") is not None and e["owner"] != caller_uid():
        raise HelperError(f"'{e['name']}' belongs to another user on this computer")
    return e, pw


def _claim(reg, user):
    """Sessions created before owners were recorded have none: the first user to start one becomes its owner."""
    with reg.locked():
        entries = reg.load()
        for x in entries:
            if x["username"] == user and x.get("owner") is None:
                x["owner"] = caller_uid()
                reg.save(entries)



def live_pids(uid):
    """Non-zombie processes whose real uid is `uid`."""
    pids = []
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open(f"/proc/{d}/status") as f:
                txt = f.read()
        except OSError:
            continue
        mu = re.search(r"^Uid:\s+(\d+)", txt, re.M)
        ms = re.search(r"^State:\s+(\S)", txt, re.M)
        if mu and int(mu.group(1)) == uid and ms and ms.group(1) != "Z":
            pids.append(int(d))
    return pids


def has_xvnc(uid):
    """True if the account owns a live Xvnc process (a stuck or slow server still counts)."""
    for pid in live_pids(uid):
        try:
            if open(f"/proc/{pid}/comm").read().strip() == "Xvnc":
                return True
        except OSError:
            pass
    return False


def user_process_names(uid):
    names = set()
    for pid in live_pids(uid):
        try:
            with open(f"/proc/{pid}/comm") as f:
                names.add(f.read().strip())
        except OSError:
            pass
        # /proc/comm truncates to 15 characters; the executable name does not.
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                argv0 = f.read(4096).split(b"\0", 1)[0].decode(errors="replace")
            base = os.path.basename(argv0)
            if base:
                names.add(base)
        except OSError:
            continue
    return sorted(name for name in names if name)


def desktop_missing(desktop):
    """Programs this desktop cannot start without. The session manager alone runs, but never becomes usable."""
    return [c for c in (DESKTOP_CMD[desktop], DESKTOP_WM.get(desktop)) if c and not shutil.which(c)]


def has_desktop(uid, desktop):
    """Require the session manager and window manager before reporting a usable desktop."""
    expected = DESKTOP_PROCESSES[desktop]
    return expected <= set(user_process_names(uid))


def kill_all(uid, grace=3.0):
    """TERM, then KILL, every process of the account. Returns survivors."""
    if uid < MIN_UID:
        raise HelperError("refusing to signal a system account")
    for sig, wait in ((signal.SIGTERM, grace), (signal.SIGKILL, 3.0)):
        pids = live_pids(uid)
        if not pids:
            return []
        for p in pids:
            try:
                os.kill(p, sig)
            except ProcessLookupError:
                pass
        end = time.time() + wait
        while time.time() < end and live_pids(uid):
            time.sleep(0.1)
    return live_pids(uid)



def alloc_display(sessions):
    used = {s["display"] for s in sessions}
    for n in range(100, 200):
        if n not in used and not os.path.exists(f"/tmp/.X11-unix/X{n}") and not os.path.exists(f"/tmp/.X{n}-lock"):
            return n
    raise HelperError("no free display number")


def sock_path(user):
    return os.path.join(RUN_DIR, user, "vnc.sock")


def uid_of(user):
    return pwd.getpwnam(user).pw_uid


def game_gpu_env(path):
    """Session env that makes games pick the chosen GPU (PRIME offload / Vulkan).

    Flatpak forwards these variables into its sandbox, which is why Sober sees them.
    """
    if path == "auto":
        return {}
    sysfs = f"/sys/class/drm/{os.path.basename(path)}/device"
    try:
        with open(f"{sysfs}/vendor") as f:
            vendor = f.read().strip().removeprefix("0x")
        with open(f"{sysfs}/device") as f:
            device = f.read().strip().removeprefix("0x")
        driver = os.path.basename(os.readlink(f"{sysfs}/driver"))
    except OSError:
        return {}
    # Vulkan only. DRI_PRIME / NVIDIA GLX offload need a Mesa driver behind the
    # card and a server on the same device; with an AMD-backed Xvnc they make GL
    # apps fail with "driver (null)" and DRI3 BadAlloc. Kept: Vulkan selection.
    del driver
    return {"MESA_VK_DEVICE_SELECT": f"{vendor}:{device}"}


def _node_driver(path):
    try:
        return os.path.basename(os.readlink(
            f"/sys/class/drm/{os.path.basename(path)}/device/driver"))
    except OSError:
        return ""


def session_gpu_plan(gpu, game_gpu):
    """Keep the Xvnc desktop and its games on one GPU to avoid cross-GPU DRI3 crashes."""
    if gpu not in ("off", "auto") and _node_driver(gpu) == "nvidia":
        if game_gpu in ("auto", "", None):
            game_gpu = gpu
        gpu = "auto"
    nodes = glob.glob("/dev/dri/renderD*")
    nvidia = next((n for n in nodes if _node_driver(n) == "nvidia"), None)
    other = any(_node_driver(n) != "nvidia" for n in nodes)
    if nvidia and other and gpu != "off":
        # Xvnc dies with SIGBUS when an app on NVIDIA shares a DRI3 buffer with
        # Xvnc on another GPU (TigerVNC #1772). Put Xvnc on the same GPU instead.
        if game_gpu in ("auto", "", None):
            chosen = gpu if gpu != "auto" else nvidia
        else:
            chosen = game_gpu
        return chosen, chosen
    return gpu, game_gpu


def needs_render_group():
    """True when no render node is world-accessible (Fedora: 0666; others: 0660 root:render)."""
    nodes = glob.glob("/dev/dri/renderD*")
    return bool(nodes) and not any(os.stat(n).st_mode & 0o006 == 0o006 for n in nodes)


def _ensure_gpu_groups(user, gid):
    """Add a session account to video and render so Xvnc can open DRM devices."""
    if not glob.glob("/dev/dri/card*") and not glob.glob("/dev/dri/renderD*"):
        return
    current = {grp.getgrgid(g).gr_name for g in os.getgrouplist(user, gid)}
    for name in ("video", "render"):
        if name not in current and _group_exists(name):
            run(["usermod", "-aG", name, user], check=False)


def _ensure_session_group(user):
    """Put session accounts in rerdp-sessions so polkit can deny host drive operations."""
    name = "rerdp-sessions"
    if not _group_exists(name):
        run(["groupadd", "--system", name], check=False)
    if not _group_exists(name):
        return
    try:
        gid = pwd.getpwnam(user).pw_gid
        current = {grp.getgrgid(g).gr_name for g in os.getgrouplist(user, gid)}
    except KeyError:
        return
    if name not in current:
        run(["usermod", "-aG", name, user], check=False)



OWNER_FLATPAK_APPS = ("cordial", "revolutionmacro")
OWNER_REVO_HINTS = ("revolutionmacro", "revolution-macro", "revolution.macro")


def _matches_owner_app(name):
    text = str(name or "").lower()
    return any(word in text for word in OWNER_FLATPAK_APPS + OWNER_REVO_HINTS)


def _owner_flatpak_root(owner_uid):
    if owner_uid is None:
        return None
    try:
        owner = pwd.getpwuid(owner_uid)
    except KeyError:
        return None
    base = os.path.join(owner.pw_dir, ".local", "share", "flatpak")
    return base if os.path.isdir(base) and not os.path.islink(base) else None


def _session_dir(pw, parts, create=True):
    try:
        fd = cordial_profiles._open_session_dir(pw.pw_dir, parts, pw.pw_uid, pw.pw_gid, create=create)
    except cordial_profiles.ProfileError:
        return None
    os.close(fd)
    return os.path.join(pw.pw_dir, *parts)


def _owner_flatpak_app(e, app_id):
    """True when the desktop owner has this app, or any newer Revo ID, installed."""
    owner_uid = e.get("owner")
    if owner_uid is None:
        return False
    root = _owner_flatpak_root(owner_uid)
    if not root:
        return False
    path = os.path.join(root, "app", app_id)
    if os.path.isdir(path) and not os.path.islink(path):
        return True
    if any(hint in str(app_id).lower() for hint in ("revolution", "revo")):
        base = os.path.join(root, "app")
        try:
            for name in os.listdir(base):
                full = os.path.join(base, name)
                if any(hint in name.lower() for hint in OWNER_REVO_HINTS) \
                        and os.path.isdir(full) and not os.path.islink(full):
                    return True
        except OSError:
            pass
    return False


def _expose_owner_flatpaks(pw, owner_uid):
    """Mount the desktop owner's user-installed Cordial/Revo and runtimes read-only
    into the session account, so its Flatpak sees them like system installs do."""
    if owner_uid is None or owner_uid == pw.pw_uid:
        return
    root = _owner_flatpak_root(owner_uid)
    if not root:
        return
    for category in ("app", "runtime"):
        source_root = os.path.join(root, category)
        if not os.path.isdir(source_root) or os.path.islink(source_root):
            continue
        target_root = _session_dir(pw, (".local", "share", "flatpak", category))
        if not target_root:
            continue
        try:
            names = sorted(os.listdir(source_root))
        except OSError:
            continue
        for name in names:
            if category == "app" and not _matches_owner_app(name):
                continue
            if name in ("", ".", "..") or "/" in name:
                continue
            source = os.path.join(source_root, name)
            try:
                info = os.lstat(source)
            except OSError:
                continue
            if not stat.S_ISDIR(info.st_mode):
                continue
            target = os.path.join(target_root, name)
            if cordial_profiles.is_mount(target):
                continue
            if os.path.lexists(target):
                try:
                    target_info = os.lstat(target)
                    if not stat.S_ISDIR(target_info.st_mode) or os.listdir(target):
                        continue
                except OSError:
                    continue
            else:
                try:
                    os.mkdir(target, 0o700)
                    os.chown(target, pw.pw_uid, pw.pw_gid, follow_symlinks=False)
                except OSError:
                    continue
            mounted = subprocess.run(["mount", "--bind", source, target], stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, check=False, timeout=30)
            if mounted.returncode == 0:
                subprocess.run(["mount", "-o", "remount,bind,ro", target],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=30)


def _unmount_owner_flatpaks(pw):
    base = _session_dir(pw, (".local", "share", "flatpak"), create=False)
    if not base:
        return
    for category in ("app", "runtime"):
        target_root = os.path.join(base, category)
        try:
            names = os.listdir(target_root)
        except OSError:
            continue
        for name in names:
            target = os.path.join(target_root, name)
            if cordial_profiles.is_mount(target):
                subprocess.run(["umount", target], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, check=False, timeout=30)


def _stop(e, pw):
    user = e["username"]
    if SYSTEMD:
        run(["systemctl", "stop", f"rerdp-{user}.service"], check=False)
        run(["systemctl", "stop", f"user@{pw.pw_uid}.service"], check=False)
    left = kill_all(pw.pw_uid)
    _unmount_owner_flatpaks(pw)
    n = e["display"]
    for f in (f"/tmp/.X{n}-lock", f"/tmp/.X11-unix/X{n}"):
        try:
            if os.stat(f).st_uid == pw.pw_uid:
                os.unlink(f)
        except OSError:
            pass
    shutil.rmtree(os.path.join(RUN_DIR, user), ignore_errors=True)
    return left



_LOG_ESCAPE = re.compile(
    r"\x1b\[[0-9;?]*[ -/]*[@-~]"              # 7-bit CSI
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")    # OSC ... (BEL or ST)


def _scrub(value):
    """One safe log token: strip ANSI CSI and OSC escape sequences, then turn every
    C0/C1 control character (newlines included) and DEL into a space, keeping normal
    printable UTF-8 names intact. So a value cannot forge a log line (finding #9)."""
    text = _LOG_ESCAPE.sub("", str(value))
    return "".join(ch if (" " <= ch <= "~") or ch >= "\xa0" else " " for ch in text)


def hlog(line):
    if not LOGGING:
        return
    try:
        os.makedirs(LOG_DIR, mode=0o755, exist_ok=True)
        path = os.path.join(LOG_DIR, "helper.log")
        if os.path.exists(path) and os.path.getsize(path) > LOG_MAX:
            os.replace(path, path + ".1")
        fresh = not os.path.exists(path)
        with open(path, "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + _scrub(line) + "\n")
        if fresh:
            os.chmod(path, 0o640)
            # The desktop owner reads this through the file manager (tests/integration.py
            # asserts it), so the read grant stays. helper.log is shared across callers; a
            # per-uid log would remove the residual multi-user read exposure but changes the
            # log layout, so that is left as a maintainer decision (see the review).
            run(["setfacl", "-m", f"u:{caller_uid()}:r", path], check=False)
    except (OSError, HelperError):
        pass


def _summary(a):
    parts = [_scrub(a.verb)]
    for k in ("user", "name", "desktop", "profile", "action"):
        v = getattr(a, k, None)
        if v:
            parts.append(f"{k}={_scrub(v)}")
    if getattr(a, "archive", None):
        parts.append("archive=" + _scrub(os.path.basename(a.archive)))
    return " ".join(parts)


def _logdir(user):
    d = os.path.join(LOG_DIR, user)
    os.makedirs(d, mode=0o755, exist_ok=True)
    os.chmod(d, 0o755)
    return d


def _log_file(path, owner_uid=None, owner_gid=None):
    """Create a log file as root (no symlink following) so a session account cannot redirect it."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600 if owner_uid is not None else 0o640)
    os.close(fd)
    if owner_uid is not None:
        os.chown(path, owner_uid, owner_gid)
    run(["setfacl", "-m", f"u:{caller_uid()}:r", path], check=False)


def cmd_viewer_log(a):
    e, _pw = managed(Registry(STATE_DIR), a.user)
    raw = sys.stdin.read(16 * 1024 + 1)
    if not LOGGING or not raw.strip():
        return {"saved": False}
    raw = raw[-16 * 1024:]
    path = os.path.join(_logdir(e["username"]), "viewer.log")
    if os.path.exists(path) and os.path.getsize(path) > LOG_MAX:
        os.replace(path, path + ".1")
    _log_file(path)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
    with os.fdopen(fd, "a") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + "vncviewer output:\n")
        f.write(raw + ("" if raw.endswith("\n") else "\n"))
    return {"saved": True, "bytes": len(raw)}



WRITER = r"""
import json, os, sys
d = json.load(sys.stdin)
home = os.environ["HOME"]
a_dir = os.path.join(home, ".config", "autostart")
r_dir = os.path.join(home, ".config", "rerdp")
script = os.path.join(r_dir, "autostart.sh")
entry = os.path.join(a_dir, "rerdp-startup.desktop")
if d["script"] is None:
    for p in (script, entry):
        try:
            os.unlink(p)
        except OSError:
            pass
    sys.exit(0)
os.makedirs(a_dir, exist_ok=True)
os.makedirs(r_dir, exist_ok=True)
with open(script + ".new", "w") as f:
    f.write(d["script"])
os.chmod(script + ".new", 0o700)
os.replace(script + ".new", script)
with open(entry + ".new", "w") as f:
    f.write("[Desktop Entry]\nType=Application\nName=ReRDP startup apps\nExec=" + d["exec"]
            + "\nNoDisplay=true\nX-GNOME-Autostart-enabled=true\n")
os.replace(entry + ".new", entry)
"""


def _clean_apps(raw):
    try:
        cfg = json.loads(raw)
    except ValueError:
        raise HelperError("startup apps: invalid data")
    apps = cfg.get("apps", []) if isinstance(cfg, dict) else None
    if not isinstance(apps, list) or len(apps) > 8:
        raise HelperError("startup apps: at most 8")
    clean, seen = [], set()
    for x in apps:
        if not isinstance(x, dict):
            raise HelperError("startup apps: invalid entry")
        i, c, d = x.get("id"), x.get("command"), x.get("delay", 0)
        if not (isinstance(i, str) and APP_ID_RE.fullmatch(i)) or i in seen:
            raise HelperError("startup apps: invalid or repeated app id")
        if not (isinstance(c, str) and 1 <= len(c) <= 500) or any(ch in c for ch in "\n\r\0"):
            raise HelperError(f"startup apps: the command for '{i}' must be 1 to 500 characters on one line")
        if isinstance(d, bool) or not isinstance(d, int) or not 0 <= d <= 600:
            raise HelperError(f"startup apps: the wait for '{i}' must be 0 to 600 seconds")
        seen.add(i)
        clean.append({"id": i, "command": c, "delay": d})
    return clean


def cmd_autostart(a):
    reg = Registry(STATE_DIR)
    e, pw = managed(reg, a.user)
    raw = sys.stdin.read()
    apps = _clean_apps(raw)
    script = None
    if apps:
        logdir = _logdir(e["username"]) if LOGGING else None
        lines = ["#!/bin/sh", "# Generated by ReRDP. Change the startup apps in ReRDP, not here."]
        for x in apps:
            out = f"{logdir}/{x['id']}.log" if logdir else "/dev/null"
            if logdir:
                _log_file(out, pw.pw_uid, pw.pw_gid)
            lines.append(f"( sleep {x['delay']}; {x['command']} ) >> {out} 2>&1 &")
        script = "\n".join(lines) + "\n"
        chk = subprocess.run(["sh", "-n"], input=script, text=True, capture_output=True)
        if chk.returncode:
            raise HelperError("a startup command has a syntax error: " + (chk.stderr.strip().splitlines() or ["?"])[-1][:120])
    payload = json.dumps({"script": script, "exec": f'/bin/sh "{pw.pw_dir}/.config/rerdp/autostart.sh"'})
    r = subprocess.run(["runuser", "-u", e["username"], "--", "env", f"HOME={pw.pw_dir}", installer.PY, "-I", "-c", WRITER],
                       input=payload, text=True, capture_output=True)
    if r.returncode:
        raise HelperError("could not write the startup apps into the account")
    return {"apps": len(apps)}


def cmd_diagnose(a):
    """Report known problems for one session, with the fix for each."""
    from . import diagnose, cordial_launch
    reg = Registry(STATE_DIR)
    e, pw = managed(reg, a.user)
    if e.get("owner") not in (None, caller_uid()):
        raise HelperError("that session belongs to another user")
    home = pw.pw_dir
    profile = cordial_profiles.read_selection(home)
    logs = ""
    try:
        directory = _logdir(pw.pw_name)
    except OSError:
        directory = None
    # Bounded, symlink-safe tails: _tail_regular caps the read, so a session account
    # cannot grow revo.log between getsize and read to OOM the root helper.
    revo_text = ""
    if directory:
        revo_text = _tail_regular(os.path.join(directory, "revo.log"), 120_000) or ""
    if directory:
        for name in ("session.log", "cordial.log"):
            logs += _tail_regular(os.path.join(directory, name), 200_000) or ""

    def installed(app):
        # Check the system install and this account's user install; a bundle is
        # user-installed by definition. The desktop owner's user install is mounted
        # into the account at session start, so accept that as installed while stopped too.
        if _owner_flatpak_app(e, app):
            return True
        if subprocess.run(["flatpak", "info", app], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0:
            return True
        return subprocess.run(["runuser", "-u", pw.pw_name, "--", "flatpak", "info", app],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0

    from . import cordial_compat
    running = bool(has_xvnc(pw.pw_uid) or probe(sock_path(pw.pw_name)))
    revo_ids = cordial_compat.installed_revo_ids()
    revo_installed = any(installed(app) for app in (revo_ids or [cordial_compat.REVO]))
    owner_home = None
    try:
        if e.get("owner") is not None:
            owner_home = pwd.getpwuid(e["owner"]).pw_dir
    except KeyError:
        owner_home = None
    graphics = "auto"
    try:
        owner_info = pwd.getpwuid(e.get("owner")) if e.get("owner") is not None else None
        if owner_info:
            cfg_path = os.path.join(owner_info.pw_dir, ".config", "rerdp", "settings.json")
            with open(cfg_path, encoding="utf-8") as stream:
                owner_cfg = json.load(stream)
            gpu = (owner_cfg.get("gpu") or {}).get(a.user, "auto")
            graphics = "software" if gpu == "off" else ("hardware" if gpu not in ("", "auto") else "auto")
    except (OSError, ValueError, KeyError, TypeError):
        pass
    cordial_ids = (cordial_launch.APP_ID, *cordial_launch.LEGACY_APP_IDS)
    cordial_installed = any(installed(app_id) for app_id in cordial_ids)
    nodes = glob.glob("/dev/dri/renderD*")
    drivers = [_node_driver(n) for n in nodes]
    mixed_gpus = "nvidia" in drivers and any(d != "nvidia" for d in drivers)
    gpu_groups_ok = True
    if nodes or glob.glob("/dev/dri/card*"):
        try:
            gid = getattr(pw, "pw_gid", None)
            if gid is None:
                gid = e.get("gid", pw.pw_uid)
            groups = {grp.getgrgid(g).gr_name for g in os.getgrouplist(pw.pw_name or e["username"], gid)}
        except OSError:
            groups = set()
        gpu_groups_ok = not any(_group_exists(name) and name not in groups
                                for name in ("video", "render"))
    facts = {
        "client": cordial_profiles.client_mode(home),
        "running": running,
        "profile": profile,
        "graphics": graphics,
        "mixed_gpus": mixed_gpus,
        "gpu_groups_ok": gpu_groups_ok,
        "cordial_installed": cordial_installed,
        "revo_installed": revo_installed,
        "sober_installed": installed("org.vinegarhq.Sober"),
        "build": cordial_launch.has_build(home),
        "owner_build": bool(owner_home and owner_home != home and cordial_launch.has_build(owner_home)),
        "sober_apk": cordial_launch.sober_apk(home) is not None,
        "logs": diagnose.log_flags(logs),
    }
    return {"issues": diagnose.analyze(facts), "revo": diagnose.recent_revo(revo_text)}


def cmd_rename(a):
    """Rename a session's display name; its account and running desktop are untouched."""
    reg = Registry(STATE_DIR)
    e, _pw = managed(reg, a.user)
    if e.get("owner") not in (None, caller_uid()):
        raise HelperError("that session belongs to another user")
    name = (a.name or "").strip()
    if not 1 <= len(name) <= 64 or any(ord(c) < 32 for c in name):
        raise HelperError("use a name between 1 and 64 printable characters")
    with reg.locked():
        entries = reg.load()
        if any(x["username"] != e["username"] and x.get("name") == name for x in entries):
            raise HelperError("another session already uses that name")
        entry = next((x for x in entries if x["username"] == e["username"]), None)
        if entry is None:
            raise HelperError("session no longer exists")
        entry["name"] = name
        reg.save(entries)
    return {"name": name}


def cmd_set_geometry(a):
    reg = Registry(STATE_DIR)
    e, _pw = managed(reg, a.user)
    if e.get("owner") not in (None, caller_uid()):
        raise HelperError("that session belongs to another user")
    geometry = V.geometry(a.geometry)
    if has_xvnc(e["uid"]) or probe(sock_path(e["username"])):
        raise HelperError("stop this session before changing its resolution")
    with reg.locked():
        entries = reg.load()
        entry = next((x for x in entries if x["username"] == e["username"]), None)
        if entry is None:
            raise HelperError("session no longer exists")
        entry["geometry"] = geometry
        reg.save(entries)
    return {"geometry": geometry}


def cmd_set_desktop(a):
    reg = Registry(STATE_DIR)
    e, _pw = managed(reg, a.user)
    desktop = V.desktop(a.desktop)
    gone = desktop_missing(desktop)
    if gone:
        raise HelperError(f"{desktop.upper()} is not fully installed (missing: {', '.join(gone)}). "
                          f"Run ./install.sh --desktop {desktop} from the release folder")
    if has_xvnc(e["uid"]) or probe(sock_path(e["username"])):
        raise HelperError("stop this session before changing its desktop")
    with reg.locked():
        entries = reg.load()
        entry = next((x for x in entries if x["username"] == e["username"]), None)
        if entry is None:
            raise HelperError("session no longer exists")
        entry["desktop"] = desktop
        reg.save(entries)
    return {"desktop": desktop}



def cmd_create(a):
    name = V.session_name(a.name)
    user = V.username(a.user)
    geom = V.geometry(a.geometry)
    desk = V.desktop(a.desktop)
    raw = sys.stdin.read()
    password = V.password(raw[:-1] if raw.endswith("\n") else raw, allow_short=a.allow_short_password)
    owner = caller_uid()
    reg = Registry(STATE_DIR)
    with reg.locked():
        sessions = reg.load()
        if any(s["username"] == user for s in sessions):
            raise HelperError("that username is already used by a ReRDP session")
        if any(s["name"].lower() == name.lower() for s in sessions):
            raise HelperError("a session with that name already exists")
        if _user_exists(user) or _group_exists(user):
            raise HelperError(f"an account or group named '{user}' already exists")
        display = alloc_display(sessions)
        loginhide.hide(user)
        try:
            run(["useradd", "-m", "-s", "/bin/bash", "-c", MARKER, "--", user])
        except BaseException:
            loginhide.unhide(user)
            raise
        try:
            pw = pwd.getpwnam(user)
            if os.stat(pw.pw_dir).st_uid != pw.pw_uid:
                run(["userdel", user], check=False)     # without -r: those files are not ours to delete
                raise HelperError(f"{pw.pw_dir} is left over from an older account; choose another username")
            _set_password(user, password, a.allow_short_password and len(password) < 8)
            os.chmod(pw.pw_dir, 0o700)
            if len(os.getgrouplist(user, pw.pw_gid)) != 1:
                raise HelperError("new account unexpectedly belongs to extra groups")
        except BaseException:
            run(["userdel", "-r", user], check=False)
            loginhide.unhide(user)
            raise
        entry = {"name": name, "username": user, "uid": pw.pw_uid, "owner": owner, "display": display,
                 "geometry": geom, "desktop": desk,
                 "created": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        sessions.append(entry)
        reg.save(sessions)
    return {"session": entry}


def cmd_start(a):
    reg = Registry(STATE_DIR)
    e, pw = managed(reg, a.user)
    if ROLE == "session" and e.get("owner") is None:
        _claim(reg, e["username"])
        e["owner"] = caller_uid()
    user, uid, gid = e["username"], pw.pw_uid, pw.pw_gid
    try:
        loginhide.hide(user)
    except OSError:
        pass
    gpu = V.gpu(a.gpu)
    if gpu not in ("off", "auto") and not os.path.exists(gpu):
        raise HelperError(f"{gpu} does not exist on this computer")
    gpu, game_gpu = session_gpu_plan(gpu, V.gpu(a.game_gpu))
    sock = sock_path(user)
    # A session started by autostart has no caller, so the runtime folder may lack
    # the ACL this caller needs. Repair it before answering "already running",
    # otherwise the viewer is told the session is not running.
    udir = os.path.join(RUN_DIR, user)
    os.makedirs(udir, mode=0o700, exist_ok=True)
    # Autostart has no caller, so trust the registry owner instead: that is the
    # desktop user who must be able to reach the socket.
    viewer_uid = e.get("owner") or caller_uid()
    if viewer_uid:
        run(["setfacl", "-m", f"u:{viewer_uid}:x", udir], check=False)
    if has_xvnc(uid) and os.path.exists(sock):
        return {"already_running": True, "socket": sock, "display": e["display"]}
    missing = [c for c in BASE_TOOLS if not shutil.which(c)] + desktop_missing(e["desktop"])
    if missing:
        raise HelperError("missing programs: " + ", ".join(missing)
                          + f". Run ./install.sh --desktop {e['desktop']} from the release folder to install them")
    _stop(e, pw)
    _expose_owner_flatpaks(pw, e.get("owner"))
    _ensure_gpu_groups(user, gid)
    _ensure_session_group(user)
    caller = caller_uid()
    os.makedirs(RUN_DIR, mode=0o755, exist_ok=True)
    os.makedirs(STATE_DIR, mode=0o755, exist_ok=True)
    udir = os.path.join(RUN_DIR, user)
    os.makedirs(udir, mode=0o700, exist_ok=True)
    os.chown(udir, uid, gid)
    os.chmod(udir, 0o700)
    run(["setfacl", "-m", f"u:{caller}:x", udir])
    marker = os.path.join(udir, "revo-f1")
    try:
        if getattr(a, "revo_f1", False):
            with open(marker, "w") as stream:
                stream.write("1\n")
            os.chown(marker, uid, gid)
            os.chmod(marker, 0o600)
        else:
            os.unlink(marker)
    except OSError:
        pass
    # _stop() removed the old folder, so a marker only exists when the option is on for this start.
    if getattr(a, "nvidia_fast_present", False):
        try:
            os.close(os.open(os.path.join(udir, "nvidia-fast-present"),
                             os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
        except OSError:
            pass                                 # the boost is optional; the session must still start
    launcher = os.path.join(RUN_DIR, "launcher.sh")
    shutil.copyfile(LAUNCHER_SRC, launcher)
    os.chmod(launcher, 0o755)
    keepalive = os.path.join(RUN_DIR, "keepalive.py")
    shutil.copyfile(KEEPALIVE_SRC, keepalive)
    os.chmod(keepalive, 0o644)
    sober_window = os.path.join(RUN_DIR, "sober-window.py")
    shutil.copyfile(SOBER_WINDOW_SRC, sober_window)
    os.chmod(sober_window, 0o644)
    notify_block = os.path.join(RUN_DIR, "notification-blocker.py")
    shutil.copyfile(NOTIFY_BLOCK_SRC, notify_block)
    os.chmod(notify_block, 0o644)
    cordial_shortcut = os.path.join(RUN_DIR, "cordial-shortcut.py")
    shutil.copyfile(CORDIAL_SHORTCUT_SRC, cordial_shortcut)
    os.chmod(cordial_shortcut, 0o644)
    cordial_launch = os.path.join(RUN_DIR, "cordial_launch.py")
    shutil.copyfile(CORDIAL_LAUNCH_SRC, cordial_launch)
    os.chmod(cordial_launch, 0o644)
    wallpaper = os.path.join(RUN_DIR, "rerdp-wallpaper.png")
    shutil.copyfile(WALLPAPER_SRC, wallpaper)
    os.chmod(wallpaper, 0o644)
    lf = None
    if LOGGING:
        lf = os.path.join(_logdir(user), "session.log")
        if os.path.exists(lf):
            os.replace(lf, lf + ".1")
        _log_file(lf)
    # Revo's own output goes here however it was started, so the window can show
    # what it is doing. Created as the session user, readable by the owner.
    _log_file(os.path.join(_logdir(user), "revo.log"), pw.pw_uid, pw.pw_gid)
    _log_file(os.path.join(_logdir(user), "revo.log.1"), pw.pw_uid, pw.pw_gid)
    _log_file(os.path.join(_logdir(user), "cordial.log"), pw.pw_uid, pw.pw_gid)
    _log_file(os.path.join(_logdir(user), "cordial.log.1"), pw.pw_uid, pw.pw_gid)
    env = {"RERDP_DISPLAY": f":{e['display']}", "RERDP_SOCK": sock, "RERDP_NAME": e["name"],
           "RERDP_GEOMETRY": e["geometry"], "RERDP_DESKTOP": e["desktop"],
           "RERDP_SOBER_WINDOW": sober_window, "RERDP_CORDIAL_SHORTCUT": cordial_shortcut,
           "RERDP_CORDIAL_LAUNCH": cordial_launch, "RERDP_NOTIFY_BLOCK": notify_block,
           "RERDP_BIN": paths.BIN}
    if getattr(a, "block_notifications", False):
        env["RERDP_BLOCK_NOTIFICATIONS"] = "1"
    # A session account has no audio device, and Sober aborts (OpenSL ES: "status !=
    # SL_RESULT_SUCCESS") when SDL cannot open one. Dummy always succeeds, silently.
    env["SDL_AUDIODRIVER"] = env["SDL_AUDIO_DRIVER"] = "dummy"
    if LOGGING:
        env["RERDP_VERBOSE"] = "1"
    if gpu == "off":
        env["RERDP_RENDERNODE"] = "none"
    elif gpu != "auto":
        env["RERDP_RENDERNODE"] = gpu
    env.update(game_gpu_env(game_gpu))
    cam = camera.status()
    if cam["active"]:
        env["RERDP_XVNC"] = cam["xvnc"]
        env["RERDP_CAMERA"] = "1"
    if SYSTEMD:
        run(["systemctl", "start", f"user@{uid}.service"], check=False)
        run(["systemd-run", "--quiet", f"--unit=rerdp-{user}", f"--uid={user}", f"--gid={user}", "--collect",
             *([f"--property=StandardOutput=append:{lf}", f"--property=StandardError=append:{lf}"] if lf else []),
             f"--setenv=XDG_RUNTIME_DIR=/run/user/{uid}",
             *[f"--setenv={k}={v}" for k, v in env.items()],
             "/usr/bin/bash", launcher])
    else:
        xdg = os.path.join(udir, "xdg")
        os.makedirs(xdg, mode=0o700, exist_ok=True)
        os.chown(xdg, uid, gid, follow_symlinks=False)
        log = open(lf, "ab") if lf else subprocess.DEVNULL
        subprocess.Popen(["runuser", "-u", user, "--", "env", f"HOME={pw.pw_dir}", f"XDG_RUNTIME_DIR={xdg}",
                          *[f"{k}={v}" for k, v in env.items()], "bash", launcher],
                         stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
    end = time.time() + 45
    while time.time() < end and not os.path.exists(sock):
        time.sleep(0.2)
    if not os.path.exists(sock):
        _stop(e, pw)
        raise HelperError("the session did not start in time (see the journal or the log in " + STATE_DIR + ")")
    rfb_ready = False
    end = time.time() + 20
    while time.time() < end and has_xvnc(uid):
        if probe_rfb(sock, timeout=2.0):
            rfb_ready = True
            break
        time.sleep(0.5)
    ready = False
    if rfb_ready:
        end = time.time() + DESKTOP_READY_TIMEOUT
        while time.time() < end and has_xvnc(uid) and not has_desktop(uid, e["desktop"]):
            time.sleep(0.25)
        ready = has_xvnc(uid) and has_desktop(uid, e["desktop"])
    if not ready:
        if not rfb_ready:
            reason = "Xvnc did not pass its local VNC readiness check"
        else:
            expected = sorted(DESKTOP_PROCESSES[e["desktop"]])
            running = ", ".join(user_process_names(uid)) or "none"
            reason = (f"desktop did not become ready within {DESKTOP_READY_TIMEOUT}s; "
                      f"expected {', '.join(expected)}; running processes: {running}")
        _stop(e, pw)
        log_hint = (f"; see {os.path.join(LOG_DIR, user, 'session.log')}" if LOGGING
                    else "; enable Save logs in Settings for startup details")
        raise HelperError(reason + log_hint)
    return {"started": True, "socket": sock, "display": e["display"], "desktop": e["desktop"]}


def cmd_stop(a):
    reg = Registry(STATE_DIR)
    e, pw = managed(reg, a.user)
    left = _stop(e, pw)
    if left:
        raise HelperError(f"{len(left)} processes would not stop")
    return {"stopped": True}


def _tidy(user, remaining):
    """After a delete: drop the session's log, and when no session is left, the shared run dir."""
    try:
        os.unlink(os.path.join(STATE_DIR, f"{user}.log"))
    except OSError:
        pass
    shutil.rmtree(os.path.join(LOG_DIR, user), ignore_errors=True)
    loginhide.unhide(user)
    if not remaining:
        for f in (os.path.join(RUN_DIR, "launcher.sh"), os.path.join(RUN_DIR, "keepalive.py"),
                  os.path.join(RUN_DIR, "sober-window.py"), os.path.join(RUN_DIR, "cordial-shortcut.py"),
                  os.path.join(RUN_DIR, "cordial_launch.py")):
            try:
                os.unlink(f)
            except OSError:
                pass
        try:
            os.rmdir(RUN_DIR)
        except OSError:
            pass


def cmd_delete(a):
    if not a.confirm:
        raise HelperError("delete needs --confirm")
    user = V.username(a.user)
    reg = Registry(STATE_DIR)
    with reg.locked():
        sessions = reg.load()
        e = find_entry(reg, user)
        if e is None:
            raise HelperError(f"'{user}' is not a ReRDP session account")
        rest = [s for s in sessions if s["username"] != user]
        if not _user_exists(user):
            reg.save(rest)
            shutil.rmtree(os.path.join(RUN_DIR, user), ignore_errors=True)
            _tidy(user, rest)
            return {"deleted": True, "account_was_missing": True}
        e, pw = managed(reg, user)
        left = _stop(e, pw)
        if left:
            raise HelperError(f"{len(left)} processes would not stop; account not deleted")
        # userdel -r deletes through bind mounts, which would wipe the shared Cordial profile and its login.
        for mount in reversed(cordial_profiles.mounts_under(pw.pw_dir)):
            run(["umount", mount], check=False)
        if cordial_profiles.mounts_under(pw.pw_dir):
            raise HelperError("a shared folder is still mounted in this account; nothing was deleted. "
                              "Restart the computer and try again")
        run(["userdel", "-r", user], check=False)
        if _user_exists(user):
            raise HelperError("could not remove the account")
        reg.save(rest)
        _tidy(user, rest)
    return {"deleted": True}


def cmd_list(a):
    up = listening()
    return {"sessions": [dict(s, running=sock_path(s["username"]) in up) for s in Registry(STATE_DIR).load()]}


def cmd_set_camera(a):
    installer.set_tigervnc_choice(a.mode == "patched")
    return {"mode": a.mode}


def _tail_regular(path, limit):
    """Tail a regular file safely: never follow a symlink, never block on a FIFO,
    bounded read, UTF-8 with replacement. Returns None for a non-regular file."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        if st.st_size > limit:
            os.lseek(fd, st.st_size - limit, os.SEEK_SET)
        chunks, remaining = [], limit
        while remaining > 0:
            block = os.read(fd, remaining)
            if not block:
                break
            chunks.append(block)
            remaining -= len(block)
    finally:
        os.close(fd)
    data = b"".join(chunks)
    if st.st_size > limit and b"\n" in data:
        data = data.split(b"\n", 1)[1]            # drop the partial first line
    return data.decode("utf-8", "replace")


def cmd_logs(_a):
    """Recent logs for the caller's OWN sessions, plus environment facts.

    Finding #3: scope to the invoking user's sessions, so an active local user can
    no longer read another account's session logs through this verb. Each file is
    read with O_NOFOLLOW and must be a regular file, so a symlink or FIFO planted at
    a log path cannot redirect the read or stall the root helper.
    """
    try:
        scope = {None, caller_uid()}
    except HelperError:
        scope = set()                             # unknown caller -> no session logs
    owned = set()
    for entry in Registry(STATE_DIR).load():
        username = entry.get("username")
        if entry.get("owner") in scope and isinstance(username, str):
            try:
                owned.add(V.username(username))
            except V.ValidationError:
                continue
    candidates = []
    for username in owned:
        directory = os.path.join(LOG_DIR, username)
        try:
            for name in os.listdir(directory):
                if name.endswith(".log"):
                    candidates.append(os.path.join(directory, name))
        except OSError:
            continue
    files = sorted(candidates)[-6:]
    parts = [f"ReRDP {__version__}",
             f"tigervnc choice={camera.preference()}",
             "integrity=" + json.dumps(camera.integrity())]
    for path in files:
        text = _tail_regular(path, 20000)
        if text is not None:
            parts.append(f"== {path}\n{text}")
    if not files:
        parts.append("No session logs found. Turn on Settings -> Save logs and reproduce the problem.")
    return {"text": "\n".join(parts)[-80000:]}


def cmd_update(a):
    if not os.path.isabs(a.archive) or not os.path.isfile(a.archive):
        raise HelperError("give the full path of an archive file")
    result = installer.update_from_archive(a.archive)
    # The in-app updater cannot install packages, so report what is still missing
    # and let the GUI tell the user to run the terminal installer.
    result["missing"] = requirements.missing()
    return result


def cmd_rollback(a):
    return installer.rollback()


def _profile_library():
    owner, actor, session = cordial_profiles.identities(caller_uid(), Registry(STATE_DIR).load())
    return cordial_profiles.Library(cordial_profiles.STORE, cordial_profiles.VIEWS,
                                    owner, actor, session)


def cmd_profile(a):
    lib = _profile_library()
    action = a.action
    if action == "catalog":
        return lib.catalog()
    if action == "create":
        if not a.profile:
            raise HelperError("give a profile name")
        return lib.create(a.profile, a.username or "")
    if action == "label":
        if not a.profile:
            raise HelperError("give a profile name")
        return lib.label(a.profile, a.username or "")
    if action == "delete":
        if not a.profile:
            raise HelperError("give a profile name")
        return lib.delete(a.profile)
    if action == "claim":
        if not a.profile or not a.supervisor:
            raise HelperError("give a profile and the launching process")
        return lib.claim(a.profile, a.supervisor)
    if action == "release":
        if not a.profile or not a.token:
            raise HelperError("give a profile and its release token")
        return lib.release(a.profile, a.token)
    if action == "import":
        source = os.path.join(lib.owner.pw_dir, ".var", "app", "io.github.luohoa97.Cordial",
                              "data", "cordial", "profiles")
        if not os.path.isdir(source):
            return {"imported": []}
        return {"imported": lib.import_flatpak(source)}
    if action in ("status", "select", "render", "client", "fps"):
        if not a.user:
            raise HelperError("give a session account")
        entry, pw = managed(Registry(STATE_DIR), a.user)
        if entry.get("owner") != caller_uid():
            raise HelperError("that session belongs to another user")
        if action == "render":
            if a.value:
                cordial_profiles.write_render_mode(pw.pw_dir, pw.pw_uid, pw.pw_gid, a.value)
            return {"value": cordial_profiles.render_mode(pw.pw_dir)}
        if action == "client":
            if a.value:
                cordial_profiles.write_client_mode(pw.pw_dir, pw.pw_uid, pw.pw_gid, a.value)
            return {"value": cordial_profiles.client_mode(pw.pw_dir)}
        if action == "fps":
            if a.value:
                cordial_profiles.write_fps(pw.pw_dir, pw.pw_uid, pw.pw_gid, a.value)
            return {"value": cordial_profiles.fps_mode(pw.pw_dir)}
        if action == "select":
            if not a.profile:
                raise HelperError("give a profile name")
            rows = lib.catalog()["profiles"]
            if not any(row["name"] == a.profile for row in rows):
                raise HelperError("no such Cordial profile")
            cordial_profiles.write_selection(pw.pw_dir, pw.pw_uid, pw.pw_gid, a.profile)
            cordial_profiles.provision_shortcuts(pw.pw_dir, pw.pw_uid, pw.pw_gid)
            runtime = f"/run/user/{pw.pw_uid}"
            if os.path.isdir(runtime):
                run(["runuser", "-u", pw.pw_name, "--", "env", f"HOME={pw.pw_dir}",
                     f"XDG_RUNTIME_DIR={runtime}",
                     f"DBUS_SESSION_BUS_ADDRESS=unix:path={runtime}/bus",
                     paths.BIN, "cordial-shims"], check=False)
            if shutil.which("update-desktop-database"):
                run(["runuser", "-u", pw.pw_name, "--", "env", f"HOME={pw.pw_dir}",
                     "update-desktop-database", os.path.join(pw.pw_dir, ".local/share/applications")],
                    check=False)
            if shutil.which("xdg-mime"):
                for scheme in ("x-scheme-handler/roblox", "x-scheme-handler/roblox-player"):
                    run(["runuser", "-u", pw.pw_name, "--", "env",
                         f"HOME={pw.pw_dir}", "xdg-mime", "default",
                         "rerdp-cordial.desktop", scheme], check=False)
        name = cordial_profiles.read_selection(pw.pw_dir)
        row = next((r for r in lib.catalog()["profiles"] if r["name"] == name), None)
        missing = []
        flatpak_bin = shutil.which("flatpak")
        if flatpak_bin:
            from . import cordial_compat
            app_ids = ["io.github.luohoa97.Cordial"]
            revo_ids = cordial_compat.installed_revo_ids()
            app_ids.extend(revo_ids or [cordial_compat.REVO])
            for app_id in app_ids:
                if _owner_flatpak_app(entry, app_id):
                    continue
                probe = subprocess.run(
                    ["runuser", "-u", pw.pw_name, "--", "env", f"HOME={pw.pw_dir}",
                     flatpak_bin, "info", app_id],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if probe.returncode:
                    missing.append(app_id)
        return {"profile": row, "missing": missing}
    raise HelperError("unknown profile action")


def main(argv=None, role=None):
    ap = argparse.ArgumentParser(prog="rerdp-helper", allow_abbrev=False)
    ap.add_argument("--log", action="store_true", help="save a log in /var/log/rerdp (on by default in the app)")
    sub = ap.add_subparsers(dest="verb", required=True)
    c = sub.add_parser("create", allow_abbrev=False)
    c.add_argument("--name", required=True)
    c.add_argument("--user", required=True)
    c.add_argument("--geometry", default="1366x768")
    c.add_argument("--desktop", default="mate")
    c.add_argument("--allow-short-password", action="store_true")
    for v in ("start", "stop", "autostart"):
        sp = sub.add_parser(v, allow_abbrev=False)
        sp.add_argument("--user", required=True)
        if v == "start":
            sp.add_argument("--gpu", default="auto", help="auto (default), off (software), or /dev/dri/renderDnnn")
            sp.add_argument("--block-notifications", action="store_true")
            sp.add_argument("--nvidia-fast-present", action="store_true", help="experimental faster NVIDIA frames in Cordial")
            sp.add_argument("--revo-f1", action="store_true", help="press F1 once when Revo next loads")
        sp.add_argument("--game-gpu", default="auto", help="auto (default) or /dev/dri/renderDnnn for games")
    dg = sub.add_parser("diagnose", allow_abbrev=False)
    dg.add_argument("--user", required=True)
    rn = sub.add_parser("rename", allow_abbrev=False)
    rn.add_argument("--user", required=True)
    rn.add_argument("--name", required=True)
    sd = sub.add_parser("set-desktop", allow_abbrev=False)
    sd.add_argument("--user", required=True)
    sd.add_argument("--desktop", choices=tuple(DESKTOP_CMD), required=True)
    sg = sub.add_parser("set-geometry", allow_abbrev=False)
    sg.add_argument("--user", required=True)
    sg.add_argument("--geometry", required=True)
    sc = sub.add_parser("set-camera", allow_abbrev=False)
    sc.add_argument("--mode", choices=("patched", "official"), required=True)
    sub.add_parser("logs", allow_abbrev=False)
    pf = sub.add_parser("profile", allow_abbrev=False)
    pf.add_argument("action", choices=("catalog", "create", "label", "delete", "claim", "release", "import",
                                      "status", "select", "render", "client", "fps"))
    pf.add_argument("--profile")
    pf.add_argument("--user")
    pf.add_argument("--username")
    pf.add_argument("--value")
    pf.add_argument("--supervisor", type=int)
    pf.add_argument("--token")
    vl = sub.add_parser("viewer-log", allow_abbrev=False)
    vl.add_argument("--user", required=True)
    d = sub.add_parser("delete", allow_abbrev=False)
    d.add_argument("--user", required=True)
    d.add_argument("--confirm", action="store_true")
    u = sub.add_parser("update", allow_abbrev=False)
    u.add_argument("--archive", required=True)
    sub.add_parser("rollback")
    sub.add_parser("list")
    a = ap.parse_args(argv)
    global LOGGING, ROLE
    LOGGING, ROLE = a.log, role
    try:
        if os.geteuid() != 0:
            raise HelperError("must run as root (use pkexec or sudo)")
        if role is not None and a.verb not in ROLES[role]:
            raise HelperError(f"'{a.verb}' is not available through this entry point")
        os.umask(0o022)
        res = {"create": cmd_create, "start": cmd_start, "stop": cmd_stop, "set-desktop": cmd_set_desktop,
               "set-geometry": cmd_set_geometry, "rename": cmd_rename, "diagnose": cmd_diagnose,
               "viewer-log": cmd_viewer_log, "delete": cmd_delete,
               "set-camera": cmd_set_camera, "logs": cmd_logs, "profile": cmd_profile,
               "list": cmd_list, "update": cmd_update, "rollback": cmd_rollback, "autostart": cmd_autostart}[a.verb](a)
        hlog(f"{_summary(a)} ok")
        print(json.dumps({"ok": True, **res}))
        return 0
    except (HelperError, V.ValidationError, installer.InstallError, cordial_profiles.ProfileError) as e:
        hlog(f"{_summary(a)} error: {e}")
        print(json.dumps({"ok": False, "error": str(e)}))
        return 1
    except OSError as e:
        hlog(f"{_summary(a)} system error: {e}")
        print(json.dumps({"ok": False, "error": f"system error: {e}"}))
        return 1
    except Exception as e:
        print(json.dumps({"ok": False, "error": f"internal error: {type(e).__name__}"}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
