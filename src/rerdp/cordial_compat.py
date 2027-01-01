#!/usr/bin/env python3
"""X11 Revo→Cordial compatibility; installed Flatpaks are not modified."""
import argparse
import ctypes as C
from ctypes.util import find_library
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time

SOBER = "org.vinegarhq.Sober"
CORDIAL = "io.github.luohoa97.Cordial"
CORDIAL_IDS = (CORDIAL, "io.github.luohua97.Cordial", "io.github.luoha97.Cordial")
REVO = "com.revolutionmacro.RevolutionMacro"
SPAWN_CANDIDATES = ("/usr/bin/flatpak-spawn", "/usr/local/bin/flatpak-spawn",
                    "/usr/libexec/flatpak-xdg-utils/flatpak-spawn",
                    "/usr/lib/flatpak-xdg-utils/flatpak-spawn",
                    "/usr/libexec/flatpak-spawn")


def flatpak_spawn_path():
    for path in SPAWN_CANDIDATES:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    found = shutil.which("flatpak-spawn")
    if found:
        return found
    return None


SPAWN = flatpak_spawn_path() or SPAWN_CANDIDATES[0]
from . import paths
CLI = paths.BIN if os.path.exists(paths.BIN) else sys.executable
REGISTRY = "/var/lib/rerdp/sessions.json"


def desktop_error(message):
    if shutil.which("notify-send"):
        subprocess.run(["notify-send", "ReRDP", str(message)[:500]],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def report(event, **fields):
    """Never record command arguments: join links can contain login tickets."""
    path = os.environ.get("RERDP_REVO_MASK_LOG")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"time": time.time(), "event": event, **fields}) + "\n")


def request_shape(argv):
    safe = {"env", "flatpak", "sh", "bash", "xdg-open", "run", "info", "ps", "list", "kill",
            "--host", "--watch-bus", "--clear-env", "-c", "-lc", SOBER, CORDIAL}
    return [Path(a).name if Path(a).name in safe else
            a.split("=", 1)[0] if a.startswith("--") and "=" in a else "<arg>" for a in argv]


def redirect(argv, profile):
    """Return (argv, operation). Preserve argument boundaries and spawn options."""
    argv = list(argv)
    for i, arg in enumerate(argv):
        if Path(arg).name in ("sh", "bash") and i + 2 < len(argv) and argv[i + 1] in ("-c", "-lc"):
            script = argv[i + 2]
            if SOBER not in script and "flatpak" not in script:
                continue
            lexer = shlex.shlex(script, posix=True, punctuation_chars=";&|<>")
            lexer.whitespace_split = True
            tokens = list(lexer)
            # Only a single, literal command is understood; do not reinterpret a shell program.
            if (any(t and all(c in ";&|<>" for c in t) for t in tokens)
                    or any(c in script for c in ("`", "$", "\n"))):
                if SOBER in script:
                    raise ValueError("unrecognized Sober shell request; blocked")
                continue
            rewritten, operation = redirect(tokens, profile)
            if operation:
                argv[i + 2] = shlex.join(rewritten)
                return argv, operation
    for i, arg in enumerate(argv):
        if Path(arg).name != "flatpak":
            continue
        tail = argv[i + 1:]
        operation = next((a for a in tail if a in ("run", "info", "ps", "list", "kill", "update")), None)
        if operation in ("ps", "list"):
            return argv, "table"
        if not any(a == SOBER or a.startswith(SOBER + "//") for a in tail):
            continue
        app_index = next((j for j in range(i + 1, len(argv))
                          if argv[j] == SOBER or argv[j].startswith(SOBER + "//")), None)
        if app_index is None:
            continue
        if operation == "run":
            rest = argv[app_index + 1:]
            link = next((a for a in rest if a.startswith(("roblox:", "roblox-player:"))), None)
            before = [a for a in argv[:app_index] if not a.startswith("--command=")]
            return before + ["--socket=x11", "--nosocket=wayland", "--env=CORDIAL_X11=1",
                             CORDIAL, "--profile", profile, "--play"] + ([link] if link else []), "run"
        if operation == "info":
            argv[app_index] = CORDIAL
            return argv, "info"
        if operation == "kill":
            # Resolve a profile-specific instance on the host; never kill every Cordial.
            return argv[:i] + [CLI, "cordial-compat", "--kill-profile", profile], "kill"
        raise ValueError("unsupported Sober Flatpak operation; blocked")
    # Only a positional app token is a Sober request. Options may legitimately
    # name Sober's path, e.g. --filesystem=~/.var/app/org.vinegarhq.Sober/...;
    # blocking those broke ordinary `flatpak build-finish`/install commands.
    if any(a == SOBER or a.startswith(SOBER + "//") for a in argv if not a.startswith("-")):
        raise ValueError("unrecognized Sober request; blocked")
    return argv, ""


def current_session_name():
    try:
        with open(REGISTRY) as f:
            entries = json.load(f).get("sessions", [])
        found = next((e.get("name") for e in entries if e.get("uid") == os.getuid()), None)
        if found:
            return found
    except (OSError, ValueError):
        pass
    try:
        import pwd
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return None


def stop_cordial_for_restart(profile):
    """Close this session's Cordial so the next launch can join the new link."""
    from . import client
    kill_profile(profile)
    for _ in range(40):
        row = next((p for p in client.profile_catalog()["profiles"] if p["name"] == profile), None)
        if not row or not row.get("busy"):
            return
        time.sleep(0.25)
    raise ValueError("Cordial did not close; close it and try the link again")


def wait_for_cordial(timeout=30, proc=None):
    """Wait until Revo can see a game window, like bss-hub's cordial-arrive."""
    display = os.environ.get("DISPLAY")
    if not display:
        shown = subprocess.run(["systemctl", "--user", "show-environment"],
                               stdout=subprocess.PIPE, text=True, check=False).stdout
        display = next((line[8:] for line in shown.splitlines() if line.startswith("DISPLAY=")), None)
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if proc is not None and proc.poll() is not None:
            return False
        listing = subprocess.run(["/usr/bin/flatpak", "ps", "--columns=application"],
                                 stdout=subprocess.PIPE, text=True, check=False).stdout
        if CORDIAL in listing.splitlines():
            if not display or not shutil.which("xdotool"):
                return True
            env = dict(os.environ, DISPLAY=display)
            for cls in ("sober", "Cordial", "cordial", *CORDIAL_IDS):
                found = subprocess.run(["xdotool", "search", "--onlyvisible", "--class", cls],
                                       stdout=subprocess.PIPE, text=True, check=False, env=env)
                if found.returncode == 0 and found.stdout.strip():
                    return True
        time.sleep(0.25)
    return False


def start_cordial(profile, uri):
    """Run the launcher detached and wait for its window, like bss-hub's cordial-join."""
    from . import cordial_launch
    if not cordial_launch.installed_app_id("/usr/bin/flatpak"):
        raise ValueError("Cordial is not installed as a Flatpak on this computer")
    command = [CLI, "cordial-launch", "--profile", profile]
    if uri:
        command += ["--uri", uri]
    # Keep the launcher's own error; without it Revo only sees a timeout and the
    # real reason (profile refusal, missing app) stays buried in session.log.
    errors = tempfile.TemporaryFile()
    try:
        proc = subprocess.Popen(command, start_new_session=True, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=errors)
        if not wait_for_cordial(proc=proc):
            errors.seek(0)
            lines = errors.read().decode(errors="replace").strip().splitlines()
            detail = lines[-1][:300] if lines else ""
            raise ValueError("Cordial did not open a game window in time"
                             + (f": {detail}" if detail else ""))
    finally:
        errors.close()


def spawn(argv, profile, host=False):
    try:
        args, operation = redirect(argv, profile)
    except ValueError as exc:
        report("blocked", reason=str(exc), request=request_shape(argv))
        print(f"Revo mask: {exc}", file=sys.stderr)
        return 2
    report("spawn", operation=operation or "passthrough", request=request_shape(argv))
    if operation == "table":
        command = args if host else [SPAWN, *args]
        result = subprocess.run(command, stdout=subprocess.PIPE, check=False)
        output = result.stdout
        for app_id in CORDIAL_IDS:
            output = output.replace(app_id.encode(), SOBER.encode())
        sys.stdout.buffer.write(output)
        return result.returncode
    if operation == "run":
        uri = next((a for a in args if a.startswith(("roblox:", "roblox-player:"))), None)
        try:
            start_cordial(profile, uri)
        except Exception as exc:
            report("blocked", reason=str(exc))
            print(f"Revo mask: {exc}", file=sys.stderr)
            return 2
        return 0
    if operation == "kill":
        if host:
            return kill_profile(profile)
        return subprocess.run([SPAWN, *args], check=False).returncode
    if operation == "info" and not host:
        args = [SPAWN, *args]
    os.execv(args[0], args)


def profile_process(argv, profile):
    return (bool(argv) and Path(argv[0]).name.startswith("cordial")
            and any(argv[i:i + 2] == ["--profile", profile] or argv[i] == "--profile=" + profile
                    for i in range(len(argv))))


def matching_instances(instances, processes, profile):
    """Match actual process ancestry, not a global pkill pattern or game caption."""
    matches = []
    for instance, root, app in instances:
        if app not in CORDIAL_IDS and "cordial" not in app.lower():
            continue
        for pid, (parent, argv) in processes.items():
            if not profile_process(argv, profile):
                continue
            seen = set()
            while pid in processes and pid not in seen:
                if pid == root:
                    matches.append(instance)
                    break
                seen.add(pid)
                pid = processes[pid][0]
    return sorted(set(matches))


def kill_profile(profile):
    table = subprocess.check_output(
        ["/usr/bin/flatpak", "ps", "--columns=instance,pid,application"], text=True)
    instances = []
    for line in table.splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[1].isdigit():
            instances.append((fields[0], int(fields[1]), fields[2]))
    processes = {}
    for p in Path("/proc").iterdir():
        if not p.name.isdigit():
            continue
        try:
            if p.stat().st_uid != os.getuid():
                continue
            status = (p / "stat").read_text().rsplit(")", 1)[1].split()
            argv = (p / "cmdline").read_bytes().decode(errors="replace").rstrip("\0").split("\0")
            processes[int(p.name)] = (int(status[1]), argv)
        except (OSError, ValueError, IndexError):
            continue
    found = matching_instances(instances, processes, profile)
    if not found:
        print("Revo mask: no verified Cordial instance for this profile; nothing killed.", file=sys.stderr)
        return 1
    for instance in found:
        subprocess.run(["/usr/bin/flatpak", "kill", instance], check=True)
    return 0


def window_pid(window):
    """Ask XRes for the real owner; Cordial doesn't publish _NET_WM_PID."""
    class Spec(C.Structure):
        _fields_ = [("client", C.c_ulong), ("mask", C.c_uint)]
    class Value(C.Structure):
        _fields_ = [("spec", Spec), ("length", C.c_long), ("value", C.c_void_p)]
    x = C.CDLL(find_library("X11") or "libX11.so.6")
    r = C.CDLL(find_library("XRes") or "libXRes.so.1")
    x.XOpenDisplay.argtypes, x.XOpenDisplay.restype = [C.c_char_p], C.c_void_p
    x.XCloseDisplay.argtypes = [C.c_void_p]
    r.XResQueryClientIds.argtypes = [C.c_void_p, C.c_long, C.POINTER(Spec),
                                   C.POINTER(C.c_long), C.POINTER(C.POINTER(Value))]
    r.XResGetClientPid.argtypes, r.XResGetClientPid.restype = [C.POINTER(Value)], C.c_int
    r.XResClientIdsDestroy.argtypes = [C.c_long, C.POINTER(Value)]
    display = x.XOpenDisplay(None)
    if not display:
        return None
    count, values = C.c_long(), C.POINTER(Value)()
    try:
        r.XResQueryClientIds(display, 1, C.byref(Spec(int(window), 2)), C.byref(count), C.byref(values))
        pid = r.XResGetClientPid(C.byref(values[0])) if values and count.value else -1
        return str(pid) if pid > 0 else None
    finally:
        if values:
            r.XResClientIdsDestroy(count, values)
        x.XCloseDisplay(display)


def retag_windows(profile, changed):
    result = subprocess.run(
        ["xdotool", "search", "--onlyvisible", "--class",
         r"^(Cordial|cordial|cordial-shell|Cordial-shell|io\.github\.luohoa97\.Cordial|io\.github\.luohua97\.Cordial|io\.github\.luoha97\.Cordial)$"],
        text=True, capture_output=True, check=False)
    for window in result.stdout.split():
        if window in changed:
            continue
        props = subprocess.run(["xprop", "-id", window, "_NET_WM_PID", "WM_CLASS"],
                               text=True, capture_output=True, check=False).stdout
        pid = window_pid(window)
        classes = re.search(r'WM_CLASS\(STRING\) = "([^"]*)", "([^"]*)"', props)
        if not pid or not classes:
            continue
        try:
            process = Path("/proc") / pid
            if process.stat().st_uid != os.getuid():
                continue
            argv = (process / "cmdline").read_bytes().decode().rstrip("\0").split("\0")
            if not profile_process(argv, profile):
                continue
        except (OSError, UnicodeError):
            continue
        subprocess.run(["xdotool", "set_window", "--classname", "sober",
                        "--class", SOBER, window], check=True)
        changed[window] = (pid, classes[1], classes[2])
        report("window-masked", window=window)


def restore_windows(changed):
    for window, (pid, name, cls) in changed.items():
        props = subprocess.run(["xprop", "-id", window, "_NET_WM_PID", "WM_CLASS"],
                               text=True, capture_output=True, check=False).stdout
        if window_pid(window) == pid and f'"sober", "{SOBER}"' in props:
            subprocess.run(["xdotool", "set_window", "--classname", name, "--class", cls, window],
                           capture_output=True, check=False)


def ensure_user_shim():
    """Put the Flatpak/xdg-open shim in the user manager PATH Revo's host commands use."""
    base = Path.home() / ".local" / "share" / "rerdp" / "revo-bin"
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    flatpak = base / "flatpak"
    flatpak.write_text(
        "#!/bin/sh\n"
        "H=$(getent passwd \"$(id -u)\" 2>/dev/null | cut -d: -f6)\n"
        "[ -n \"$H\" ] || H=\"$HOME\"\n"
        "C=\"${XDG_CONFIG_HOME:-$H/.config}/rerdp\"\n"
        "m=$(cat \"$C/cordial-client\" 2>/dev/null)\n"
        "[ \"$m\" = sober ] && exec /usr/bin/flatpak \"$@\"\n"
        "p=$(cat \"$C/cordial-profile\" 2>/dev/null)\n"
        "case \"$p\" in ''|*[!A-Za-z0-9_-]*)\n"
        "  case \" $* \" in *\" run " + SOBER + "\"[\\ /]*|*\" run \"*\" " + SOBER + "\"[\\ /]*)\n"
        "    echo 'ReRDP: this session uses Cordial but has no Cordial profile. "
        "Choose one in the session settings.' >&2; exit 2 ;; esac\n"
        "  exec /usr/bin/flatpak \"$@\" ;; esac\n"
        "exec " + paths.BIN + " cordial-compat --flatpak \"$p\" \"$@\"\n")
    xdg = base / "xdg-open"
    xdg.write_text(
        "#!/bin/sh\n"
        "H=$(getent passwd \"$(id -u)\" 2>/dev/null | cut -d: -f6)\n"
        "[ -n \"$H\" ] || H=\"$HOME\"\n"
        "C=\"${XDG_CONFIG_HOME:-$H/.config}/rerdp\"\n"
        "m=$(cat \"$C/cordial-client\" 2>/dev/null)\n"
        "[ \"$m\" = sober ] && exec /usr/bin/xdg-open \"$@\"\n"
        "p=$(cat \"$C/cordial-profile\" 2>/dev/null)\n"
        "case \"${1:-}\" in\n"
        "  roblox:*|roblox-player:*) case \"$p\" in ''|*[!A-Za-z0-9_-]*) ;; *) "
        "exec " + paths.BIN + " cordial-compat --flatpak \"$p\" run " + SOBER + " \"$1\" ;; esac ;;\n"
        "esac\n"
        "exec /usr/bin/xdg-open \"$@\"\n")
    for path in (flatpak, xdg):
        path.chmod(0o700)
    confdir = profile_file().parent.parent / "environment.d"
    confdir.mkdir(mode=0o700, parents=True, exist_ok=True)
    (confdir / "99-rerdp-revo.conf").unlink(missing_ok=True)
    conf = confdir / "995-rerdp-revo.conf"
    conf.write_text(f"# ReRDP: answer Revo's Sober host commands\nPATH={base}:${{PATH}}\n")
    os.chmod(conf, 0o600)
    try:
        shown = subprocess.check_output(["systemctl", "--user", "show-environment"], text=True)
        old = next((line[5:] for line in shown.splitlines() if line.startswith("PATH=")), "")
        parts = old.split(":") if old else []
        if str(base) not in parts:
            subprocess.run(["systemctl", "--user", "set-environment",
                            f"PATH={base}:" + (old or "/usr/bin:/bin")], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["systemctl", "--user", "try-restart", "flatpak-session-helper.service"],
                           check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        pass


def profile_file():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(Path.home(), ".config")
    return Path(base) / "rerdp" / "cordial-profile"


def selected_profile():
    try:
        name = profile_file().read_text().strip()
    except OSError:
        return None
    return name if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name) else None


def select_profile(name):
    path = profile_file()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(name + "\n")
    os.chmod(path, 0o600)


def ensure_cordial(profile):
    """Start Cordial for Revo when it is not already running for this session."""
    from . import client
    catalog = client.profile_catalog()
    row = next((p for p in catalog["profiles"] if p["name"] == profile), None)
    if row is None:
        raise ValueError("that Cordial profile does not exist any more")
    if row.get("busy"):
        if row.get("busy_session") != current_session_name():
            raise ValueError("that profile is in use by another session")
        return
    subprocess.Popen([CLI, "cordial-launch", "--profile", profile], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if not wait_for_cordial():
        raise ValueError("Cordial did not open a window in time")


def revo_log(path=None):
    """Appendable log for Revo's own output. Past 8 MiB the last 1 MiB goes to
    revo.log.1 and the file is truncated in place: the session account owns the
    files but not the log folder, so a rename there would fail."""
    path = Path(path or (Path("/var/log/rerdp") / Path.home().name / "revo.log"))
    try:
        if path.exists() and path.stat().st_size > 8 * 1024 * 1024:
            rotated = path.with_name("revo.log.1")
            try:
                with open(path, "rb") as src:
                    size = os.fstat(src.fileno()).st_size
                    src.seek(max(0, size - 1024 * 1024))
                    tail = src.read()
                try:
                    with open(rotated, "wb") as dst:
                        dst.write(tail)
                except OSError:
                    pass
                with open(path, "r+b") as current:
                    current.truncate(0)
            except OSError:
                pass
        return path.open("ab", buffering=0)
    except OSError:
        return subprocess.DEVNULL


REVO_HINTS = ("revolutionmacro", "revolution-macro", "revolution.macro")


def matches_revo(app_id):
    text = str(app_id or "").lower()
    return app_id == REVO or any(hint in text for hint in REVO_HINTS)


def installed_revo_ids(flatpak="/usr/bin/flatpak"):
    """All installed Revolution Macro Flatpak IDs, including IDs used by newer releases."""
    found = []
    try:
        if subprocess.run([flatpak, "info", REVO], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, check=False).returncode == 0:
            found.append(REVO)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        result = subprocess.run([flatpak, "list", "--app", "--columns=application"],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, check=False, timeout=10)
        listed = getattr(result, "stdout", "")
        if isinstance(listed, str):
            for line in listed.splitlines():
                app_id = line.strip()
                if matches_revo(app_id) and app_id not in found:
                    found.append(app_id)
    except (OSError, subprocess.SubprocessError, AttributeError):
        pass
    return found


def installed_revo_id(flatpak="/usr/bin/flatpak"):
    ids = installed_revo_ids(flatpak)
    return ids[0] if ids else None


def send_vnc_key(keysym, sock=None):
    """Press and release one key through the session's VNC socket.

    Revo ignores XTEST/xdotool events under Xvnc but accepts the VNC server's own
    keyboard injection, which is the same path as a real viewer key press.
    """
    path = sock or os.environ.get("RERDP_SOCK")
    if not path:
        return False
    stream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stream.settimeout(5)
    try:
        stream.connect(path)
        def exact(n):
            data = b""
            while len(data) < n:
                chunk = stream.recv(n - len(data))
                if not chunk:
                    raise EOFError
                data += chunk
            return data
        exact(12)
        stream.sendall(b"RFB 003.008\n")
        count = exact(1)[0]
        if count == 0:
            return False
        types = exact(count)
        if 1 not in types:
            return False
        stream.sendall(b"\x01")
        if struct.unpack(">I", exact(4))[0] != 0:
            return False
        stream.sendall(b"\x01")
        head = exact(24)
        name_len = struct.unpack(">I", head[20:24])[0]
        exact(name_len)
        for down in (1, 0):
            stream.sendall(struct.pack(">BBHI", 4, down, 0, keysym))
            time.sleep(0.05)
        return True
    except (OSError, EOFError, IndexError):
        return False
    finally:
        try:
            stream.close()
        except OSError:
            pass


def press_start_hotkey():
    """Send Revo's Start hotkey (F1) so the macro starts."""
    return send_vnc_key(0xFFBE)


def consume_auto_f1():
    """Return True once if the helper marked this session start as an auto-restart."""
    sock = os.environ.get("RERDP_SOCK")
    if not sock:
        return False
    marker = Path(os.path.dirname(sock)) / "revo-f1"
    try:
        marker.unlink()
        return True
    except OSError:
        return False


def log_contains_since(path, offset, needle):
    if not path:
        return False
    try:
        with open(path, "rb") as stream:
            stream.seek(offset)
            return needle in stream.read(262144)
    except OSError:
        return False


def launch(profile):
    if not all(shutil.which(x) for x in ("flatpak", "xdotool", "xprop")) or not os.environ.get("DISPLAY"):
        raise ValueError("needs Flatpak, xdotool, xprop and an X11/XWayland display")
    if not find_library("XRes"):
        raise ValueError("needs libXRes for profile-scoped X11 window ownership checks")
    revo_id = installed_revo_id()
    if not revo_id:
        raise ValueError("Revolution Macro is not installed as a Flatpak on this computer")
    running = subprocess.check_output(["/usr/bin/flatpak", "ps", "--columns=application"], text=True)
    if revo_id in running.splitlines():
        raise ValueError("close the existing Revo first so it cannot bypass this per-run mask")
    select_profile(profile)
    ensure_user_shim()
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    state = Path(tempfile.mkdtemp(prefix="rerdp-revo-", dir=runtime or None))
    os.chmod(state, 0o700)
    log = state / "calls.jsonl"
    log.touch(mode=0o600)
    print(f"Revo mask profile: {profile}\nSanitized call trace: {log}", flush=True)
    # Do not shadow flatpak-spawn: Revo probes that host service before it will
    # start anything. The host-side flatpak shim is installed in the user manager.
    args = ["/usr/bin/flatpak", "run", "--nosocket=wayland", "--socket=x11",
            "--unset-env=WAYLAND_DISPLAY", "--env=GDK_BACKEND=x11", "--env=XDG_SESSION_TYPE=x11",
            f"--env=RERDP_REVO_MASK_LOG={log}", revo_id]
    changed = {}
    out = revo_log()
    log_path = str(getattr(out, "name", "") or "")
    log_offset = os.path.getsize(log_path) if log_path and os.path.exists(log_path) else 0
    proc = subprocess.Popen(args, stdout=out, stderr=subprocess.STDOUT)
    def stop(_signal, _frame):
        proc.terminate()
    old_handlers = {sig: signal.signal(sig, stop) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        auto_f1 = consume_auto_f1()
        start_sent = not auto_f1
        start_attempts = 0
        sent_at = None
        ready_at = None
        launched_at = time.monotonic()
        while proc.poll() is None:
            retag_windows(profile, changed)
            now = time.monotonic()
            if auto_f1 and start_sent and start_attempts < 2:
                if log_contains_since(log_path, log_offset, b"Starting Macro"):
                    start_attempts = 2
                elif now - sent_at >= 3.0 and press_start_hotkey():
                    start_attempts += 1
                    sent_at = now
                    report("revo-start-hotkey", key="F1", attempt=start_attempts)
                    print("ReRDP: sent Revo Start hotkey (F1)", flush=True)
            elif auto_f1 and not start_sent:
                ready = (log_contains_since(log_path, log_offset, b"focused key observer attached")
                         or log_contains_since(log_path, log_offset, b"X11 XInput2 global hotkeys active"))
                if ready:
                    ready_at = ready_at or now
                if (ready_at is not None and now - ready_at >= 1.0) or now - launched_at >= 30.0:
                    start_sent = press_start_hotkey()
                    if start_sent:
                        start_attempts = 1
                        sent_at = now
                        report("revo-start-hotkey", key="F1", attempt=1)
                        print("ReRDP: sent Revo Start hotkey (F1)", flush=True)
            time.sleep(0.25)
        return proc.returncode
    finally:
        restore_windows(changed)
        if out is not subprocess.DEVNULL:
            out.close()
        for sig, handler in old_handlers.items():
            signal.signal(sig, handler)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--profile")
    mode.add_argument("--spawn")
    mode.add_argument("--flatpak")
    mode.add_argument("--kill-profile")
    args, rest = parser.parse_known_args(argv)
    profile = args.profile or args.spawn or args.flatpak or args.kill_profile
    if not re.fullmatch(r"[A-Za-z0-9_-]+", profile):
        parser.error("invalid profile name")
    if args.spawn:
        return spawn(rest, profile)
    if args.flatpak:
        return spawn(["/usr/bin/flatpak", *rest], profile, host=True)
    if args.kill_profile:
        return kill_profile(profile)
    if rest:
        parser.error("unexpected launch arguments")
    return launch(profile)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"Revo mask: {error}", file=sys.stderr)
        sys.exit(1)
