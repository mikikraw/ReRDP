#!/usr/bin/env python3
"""Opt-in X11 Revo→Cordial experiment; installed Flatpaks are not modified."""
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
import subprocess
import sys
import tempfile
import time

SOBER = "org.vinegarhq.Sober"
CORDIAL = "io.github.luohoa97.Cordial"
REVO = "com.revolutionmacro.RevolutionMacro"
SPAWN = "/usr/bin/flatpak-spawn"
SCRIPT = str(Path(__file__).resolve())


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
        if SOBER not in tail:
            continue
        app_index = argv.index(SOBER, i + 1)
        if operation == "run":
            rest = argv[app_index + 1:]
            if any(not a.startswith(("roblox:", "roblox-player:")) for a in rest):
                raise ValueError("unrecognized Sober launch arguments; blocked")
            before = [a for a in argv[:app_index] if not a.startswith("--command=")]
            return before + ["--socket=x11", "--nosocket=wayland", "--env=CORDIAL_X11=1",
                             CORDIAL, "--profile", profile, "--play"] + rest, "run"
        if operation == "info":
            argv[app_index] = CORDIAL
            return argv, "info"
        if operation == "kill":
            # Resolve a profile-specific instance on the host; never kill every Cordial.
            return argv[:i] + ["/usr/bin/python3", SCRIPT, "--kill-profile", profile], "kill"
        raise ValueError("unsupported Sober Flatpak operation; blocked")
    if any(SOBER in a for a in argv):
        raise ValueError("unrecognized Sober request; blocked")
    return argv, ""


def spawn(argv, profile):
    try:
        args, operation = redirect(argv, profile)
    except ValueError as exc:
        report("blocked", reason=str(exc), request=request_shape(argv))
        print(f"Revo mask: {exc}", file=sys.stderr)
        return 2
    report("spawn", operation=operation or "passthrough", request=request_shape(argv))
    if operation == "table":
        result = subprocess.run([SPAWN, *args], stdout=subprocess.PIPE, check=False)
        sys.stdout.buffer.write(result.stdout.replace(CORDIAL.encode(), SOBER.encode()))
        return result.returncode
    os.execv(SPAWN, [SPAWN, *args])


def profile_process(argv, profile):
    return (bool(argv) and Path(argv[0]).name in ("cordial-shell", "cordial-run")
            and any(argv[i:i + 2] == ["--profile", profile] or argv[i] == "--profile=" + profile
                    for i in range(len(argv))))


def matching_instances(instances, processes, profile):
    """Match actual process ancestry, not a global pkill pattern or game caption."""
    matches = []
    for instance, root, app in instances:
        if app != CORDIAL:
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
        ["xdotool", "search", "--onlyvisible", "--class", r"^(Cordial|io\.github\.luohoa97\.Cordial)$"],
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


def launch(profile):
    if not all(shutil.which(x) for x in ("flatpak", "xdotool", "xprop")) or not os.environ.get("DISPLAY"):
        raise ValueError("needs Flatpak, xdotool, xprop and an X11/XWayland display")
    if not find_library("XRes"):
        raise ValueError("needs libXRes for profile-scoped X11 window ownership checks")
    running = subprocess.check_output(["flatpak", "ps", "--columns=application"], text=True)
    if REVO in running.splitlines():
        raise ValueError("close the existing Revo first so it cannot bypass this per-run mask")
    profile_dir = Path.home() / ".var/app" / CORDIAL / "data/cordial/profiles" / profile
    if not profile_dir.is_dir():
        raise ValueError("the selected Cordial profile does not exist")
    state = Path(tempfile.mkdtemp(prefix="revo-cordial-", dir="/tmp/opencode"))
    log = state / "calls.jsonl"
    log.touch(mode=0o600)
    for command, mode in (("flatpak-spawn", "--spawn"), ("flatpak", "--flatpak")):
        path = state / command
        path.write_text("#!/bin/sh\nexec /usr/bin/python3 " + shlex.quote(SCRIPT) + " "
                        + mode + " " + shlex.quote(profile) + ' "$@"\n')
        path.chmod(0o700)
    print(f"Revo mask profile: {profile}\nSanitized call trace: {log}", flush=True)
    args = ["flatpak", "run", f"--filesystem={Path(SCRIPT).parent}:ro", f"--filesystem={state}",
            "--nosocket=wayland", "--socket=x11", "--unset-env=WAYLAND_DISPLAY",
            "--env=GDK_BACKEND=x11", "--env=XDG_SESSION_TYPE=x11",
            f"--env=PATH={state}:/app/bin:/usr/bin", f"--env=RERDP_REVO_MASK_LOG={log}", REVO]
    changed = {}
    proc = subprocess.Popen(args)
    def stop(_signal, _frame):
        proc.terminate()
    old_handlers = {sig: signal.signal(sig, stop) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        while proc.poll() is None:
            retag_windows(profile, changed)
            time.sleep(0.25)
        return proc.returncode
    finally:
        restore_windows(changed)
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
        return spawn(["--host", "/usr/bin/flatpak", *rest], profile)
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
