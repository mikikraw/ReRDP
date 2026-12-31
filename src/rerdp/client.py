"""Unprivileged side: list sessions, ask the helpers to do things, open viewer windows."""
import glob
import json
import os
import shlex
import shutil
import subprocess
import sys
import time

from . import settings, camera, paths
from . import validate as V
from .registry import Registry, listening, probe, probe_rfb

STATE_DIR = "/var/lib/rerdp"
RUN_DIR = "/run/rerdp"
LOG_DIR = "/var/log/rerdp"
APPS = (("cordial", "ReRDP Cordial", paths.BIN + " cordial --no-ui", 2),
        ("revo", "ReRDP Revolution Macro", paths.BIN + " revo", 10))
LIBEXEC = paths.LIBEXEC


class HelperFailed(RuntimeError):
    pass


def sock_path(user):
    return os.path.join(RUN_DIR, user, "vnc.sock")


def sessions():
    up = listening()
    mine = lambda s: os.geteuid() == 0 or s.get("owner") in (None, os.getuid())
    # /proc/net/unix only lists sockets of the caller's network namespace, so an
    # isolated session is invisible there. The socket file still appears on stop.
    rows = [dict(s, running=sock_path(s["username"]) in up or os.path.exists(sock_path(s["username"])))
            for s in Registry(STATE_DIR).load() if mine(s)]
    if os.environ.get("RERDP_DEMO") != "1":
        return rows
    # Demo build: sessions that already existed stay hidden, new ones show up.
    marker = os.path.join(os.path.dirname(settings.PATH), "demo-hidden.json")
    try:
        with open(marker) as stream:
            hidden = set(json.load(stream))
    except (OSError, ValueError):
        hidden = {s["username"] for s in rows}
        try:
            os.makedirs(os.path.dirname(marker), exist_ok=True)
            with open(marker, "w") as stream:
                json.dump(sorted(hidden), stream)
        except OSError:
            pass
    return [s for s in rows if s["username"] not in hidden]


def _read_process_snapshot(uids):
    """Read lightweight CPU, RSS, and start-time data for the selected session-account UIDs."""
    if not uids:
        return []
    processes = []
    try:
        entries = os.scandir("/proc")
    except OSError:
        return processes
    with entries:
        for entry in entries:
            if not entry.name.isdigit():
                continue
            root = os.path.join("/proc", entry.name)
            try:
                with open(os.path.join(root, "status"), encoding="ascii", errors="replace") as f:
                    uid_line = next((line for line in f if line.startswith("Uid:")), None)
                if uid_line is None:
                    continue
                uid = int(uid_line.split()[1])
                if uid not in uids:
                    continue
                with open(os.path.join(root, "stat"), encoding="ascii", errors="replace") as f:
                    stat = f.read().strip()
                left, right = stat.find("("), stat.rfind(")")
                if left < 0 or right <= left:
                    continue
                comm = stat[left + 1:right]
                fields = stat[right + 2:].split()
                if len(fields) < 22 or fields[0] == "Z":
                    continue
                with open(os.path.join(root, "statm"), encoding="ascii") as f:
                    memory_fields = f.read().split()
                processes.append({
                    "pid": int(entry.name), "uid": uid, "comm": comm,
                    "starttime": int(fields[19]),
                    "cpu_ticks": int(fields[11]) + int(fields[12]),
                    "rss_pages": int(memory_fields[1]) if len(memory_fields) > 1 else 0,
                    "shared_pages": int(memory_fields[2]) if len(memory_fields) > 2 else 0,
                })
            except (OSError, ValueError, IndexError):
                continue
    return processes


def calculate_session_usage(sessions, processes=None, previous=None, now=None,
                            clock_ticks=None, page_size=None, cpu_count=None, gpu=None):
    """Return combined session CPU and private RAM and per-session Xvnc uptime, plus the next CPU sample."""
    uids = {}
    for session in sessions:
        try:
            uids[int(session["uid"])] = session["username"]
        except (KeyError, TypeError, ValueError):
            continue
    now = time.monotonic() if now is None else float(now)
    clock_ticks = int(clock_ticks or os.sysconf("SC_CLK_TCK"))
    page_size = int(page_size or os.sysconf("SC_PAGE_SIZE"))
    cpu_count = max(1, int(cpu_count or os.cpu_count() or 1))
    if processes is None:
        processes = _read_process_snapshot(set(uids))

    cpu = {}
    memory_bytes = 0
    server_starts = {}
    per_uid_memory = {}
    process_uids = {}
    for p in processes:
        try:
            uid = int(p["uid"])
            if uid not in uids:
                continue
            pid, start = int(p["pid"]), int(p["starttime"])
            ticks = max(0, int(p["cpu_ticks"]))
            cpu[(pid, start)] = ticks
            process_uids[(pid, start)] = uid
            private = max(0, int(p["rss_pages"]) - max(0, int(p.get("shared_pages", 0))))
            memory_bytes += private * page_size
            per_uid_memory[uid] = per_uid_memory.get(uid, 0) + private * page_size
            if p["comm"] == "Xvnc":
                server_starts[uid] = min(start, server_starts.get(uid, start))
        except (KeyError, TypeError, ValueError):
            continue

    cpu_percent = None
    per_uid_delta = {}
    if isinstance(previous, dict):
        interval = now - float(previous.get("time", now))
        old_cpu = previous.get("cpu", {})
        if interval > 0 and isinstance(old_cpu, dict):
            delta = sum(max(0, ticks - old_cpu.get(key, ticks)) for key, ticks in cpu.items())
            cpu_percent = delta / clock_ticks / interval / cpu_count * 100.0
            for key, ticks in cpu.items():
                uid = process_uids[key]
                per_uid_delta[uid] = per_uid_delta.get(uid, 0) + max(0, ticks - old_cpu.get(key, ticks))

    runtime = {}
    for session in sessions:
        username = session.get("username")
        try:
            uid = int(session["uid"])
        except (KeyError, TypeError, ValueError):
            continue
        start = server_starts.get(uid) if session.get("running") else None
        runtime[username] = max(0.0, now - start / clock_ticks) if start is not None else None

    per_session = {}
    for uid, username in uids.items():
        percent = None
        if cpu_percent is not None:
            percent = per_uid_delta.get(uid, 0) / clock_ticks / interval / cpu_count * 100.0
        per_session[username] = {"memory_bytes": per_uid_memory.get(uid, 0), "cpu_percent": percent,
                                 "gpu_percent": None, "vram_bytes": 0}
    if gpu:
        pid_uid = {}
        for p in processes:
            try:
                pid_uid[int(p["pid"])] = int(p["uid"])
            except (KeyError, TypeError, ValueError):
                continue
        for raw_pid, info in (gpu.get("per_pid") or {}).items():
            try:
                pid = int(raw_pid)
            except (TypeError, ValueError):
                continue
            username = uids.get(pid_uid.get(pid))
            if username not in per_session:
                continue
            entry = per_session[username]
            entry["vram_bytes"] += max(0, int((info or {}).get("vram_bytes", 0)))
            percent = (info or {}).get("gpu_percent")
            if percent is not None:
                entry["gpu_percent"] = max(entry["gpu_percent"] or 0, int(percent))
        for entry in per_session.values():
            if entry["gpu_percent"] is None and entry["vram_bytes"]:
                entry["gpu_percent"] = gpu.get("gpu_percent")

    usage = {"cpu_percent": cpu_percent, "memory_bytes": memory_bytes, "runtime_seconds": runtime,
             "per_session": per_session}
    sample = {"time": now, "cpu": cpu}
    return usage, sample


def format_runtime(seconds):
    total = max(0, int(seconds))
    hours, rest = divmod(total, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def format_memory(byte_count):
    amount = max(0, int(byte_count))
    if amount < 1024 * 1024:
        return f"{amount / 1024:.0f} KB" if amount else "0 MB"
    if amount < 1024 ** 3:
        return f"{amount / (1024 ** 2):.1f} MB"
    return f"{amount / (1024 ** 3):.1f} GB"


_GPU_CACHE = {"time": -999.0, "value": None}


def gpu_usage(force=False):
    """Return overall GPU utilisation, VRAM and per-process GPU data, or None."""
    now = time.monotonic()
    if not force and now - _GPU_CACHE["time"] < 3:
        cached = _GPU_CACHE["value"]
        return dict(cached) if cached else None
    percents, used, total = [], 0, 0
    per_pid = {}
    for card in glob.glob("/sys/class/drm/card*/device"):
        try:
            with open(os.path.join(card, "gpu_busy_percent")) as stream:
                percents.append(min(100, max(0, int(stream.read().strip()))))
        except (OSError, ValueError):
            pass
        try:
            with open(os.path.join(card, "mem_info_vram_used")) as stream:
                used += max(0, int(stream.read().strip()))
            with open(os.path.join(card, "mem_info_vram_total")) as stream:
                total += max(0, int(stream.read().strip()))
        except (OSError, ValueError):
            pass
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            result = subprocess.run(
                [smi, "--query-gpu=utilization.gpu,memory.used,memory.total",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=2, check=False)
            for line in result.stdout.splitlines():
                parts = [part.strip() for part in line.split(",")]
                if len(parts) < 3:
                    continue
                try:
                    percents.append(min(100, max(0, int(float(parts[0])))))
                    used += max(0, int(float(parts[1]) * 1024 * 1024))
                    total += max(0, int(float(parts[2]) * 1024 * 1024))
                except ValueError:
                    continue
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            result = subprocess.run(
                [smi, "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=2, check=False)
            for line in result.stdout.splitlines():
                parts = [part.strip() for part in line.split(",")]
                if len(parts) < 2:
                    continue
                try:
                    per_pid.setdefault(int(parts[0]), {})["vram_bytes"] = max(
                        0, int(float(parts[1]) * 1024 * 1024))
                except ValueError:
                    continue
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            result = subprocess.run(
                [smi, "pmon", "-c", "1"], capture_output=True, text=True, timeout=2, check=False)
            for line in result.stdout.splitlines():
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                parts = line.split()
                if len(parts) < 4:
                    continue
                try:
                    pid = int(parts[1])
                    if parts[3] != "-":
                        per_pid.setdefault(pid, {})["gpu_percent"] = min(
                            100, max(0, int(float(parts[3]))))
                except ValueError:
                    continue
        except (OSError, subprocess.SubprocessError):
            pass
    value = None
    if percents:
        value = {"gpu_percent": max(percents), "vram_used": used, "vram_total": total,
                 "per_pid": per_pid}
    _GPU_CACHE["time"], _GPU_CACHE["value"] = now, value
    return dict(value) if value else None


def format_gpu_usage(gpu):
    if not gpu:
        return ""
    text = f"GPU {max(0.0, min(100.0, float(gpu.get('gpu_percent', 0)))):.0f}%"
    if gpu.get("vram_total"):
        text += f" · VRAM {format_memory(gpu.get('vram_used', 0))} / {format_memory(gpu['vram_total'])}"
    return text


def format_session_usage(usage):
    cpu = usage.get("cpu_percent")
    cpu_text = "-" if cpu is None else f"{max(0.0, cpu):.1f}%"
    text = f"All sessions · CPU {cpu_text} · RAM {format_memory(usage.get('memory_bytes', 0))}"
    gpu = format_gpu_usage(usage.get("gpu"))
    return f"{text} · {gpu}" if gpu else text


def profile_catalog():
    return call("profiles", "profile", "catalog")


def profile_create(name, username=""):
    return call("profiles", "profile", "create", "--profile", name, "--username", username)


def profile_label(name, username):
    return call("profiles", "profile", "label", "--profile", name, "--username", username)


def profile_delete(name):
    return call("profiles", "profile", "delete", "--profile", name)


def profile_claim(name, supervisor):
    return call("profiles", "profile", "claim", "--profile", name, "--supervisor", str(supervisor))


def profile_release(name, token):
    return call("profiles", "profile", "release", "--profile", name, "--token", token)


def profile_import():
    return call("profiles", "profile", "import")


def cordial_render(user, value=None):
    args = ["profile", "render", "--user", user]
    if value:
        args += ["--value", value]
    return call("profiles", *args)


def cordial_client(user, value=None):
    args = ["profile", "client", "--user", user]
    if value:
        args += ["--value", value]
    return call("profiles", *args)


def cordial_fps(user, value=None):
    args = ["profile", "fps", "--user", user]
    if value:
        args += ["--value", value]
    return call("profiles", *args)


def cordial_status(user):
    return call("profiles", "profile", "status", "--user", user)


def cordial_select(user, name):
    return call("profiles", "profile", "select", "--user", user, "--profile", name)


def generate_username():
    used = {s["username"] for s in Registry(STATE_DIR).load()}
    n = 1
    while f"rerdp{n}" in used or os.path.exists(f"/home/rerdp{n}"):
        n += 1
    return f"rerdp{n}"


def _arg_user(args):
    for index, value in enumerate(args):
        if value == "--user" and index + 1 < len(args):
            return args[index + 1]
        if isinstance(value, str) and value.startswith("--user="):
            return value.split("=", 1)[1]
    return ""


def _helper_cmd(role):
    prod = os.path.join(LIBEXEC, f"rerdp-{role}")
    if os.path.exists(prod) and shutil.which("pkexec") and os.geteuid() != 0:
        return ["pkexec", prod]
    src = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    base = ["env", f"PYTHONPATH={src}", sys.executable, "-m", "rerdp.helper"]
    return base if os.geteuid() == 0 else ["sudo", *base]


def _no_polkit_agent(p):
    """True when pkexec had nothing to show its password prompt with (common on plain window managers)."""
    return p.returncode == 127 and any(text in (p.stderr or "") for text in (
        "No authentication agent found", "Error creating textual authentication agent"))


def _start_polkit_agent():
    """Start an installed desktop password prompt; the MATE one comes with ReRDP's MATE packages."""
    for path in sorted(glob.glob("/etc/xdg/autostart/polkit-*.desktop"), key=lambda p: "polkit-mate" not in p):
        try:
            with open(path, encoding="utf-8") as stream:
                command = next((shlex.split(line[5:]) for line in stream if line.startswith("Exec=")), [])
            if command and shutil.which(command[0]):
                subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
                time.sleep(2)                    # it has to register with polkit before the retry
                return True
        except (OSError, ValueError):
            continue
    return False


def _auth_error(p):
    """Explain a pkexec failure: 126 is a closed prompt, 127 is everything else."""
    stderr = (p.stderr or "").strip()
    if p.returncode == 126:
        return "cancelled: the password prompt was closed"
    if _no_polkit_agent(p):
        return ("no password prompt could be shown because no polkit agent is running. "
                "Install and start one, for example mate-polkit, then try again")
    if "Not authorized" in stderr:
        return "not authorised: the password was wrong, or this account may not do this"
    return stderr[-300:] or "not authorised"


def call(role, verb, *args, stdin=None):
    flags = ["--log"] if settings.logging_enabled() else []
    command = [*_helper_cmd(role), *flags, verb, *args]
    p = subprocess.run(command, input=stdin, text=True, capture_output=True)
    if _no_polkit_agent(p) and _start_polkit_agent():
        p = subprocess.run(command, input=stdin, text=True, capture_output=True)
    try:
        res = json.loads(p.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        message = (_auth_error(p) if p.returncode in (126, 127) else
                   (p.stderr.strip()[-300:] or "no answer from the helper"))
        from .webhook import notify_error
        notify_error(f"{verb} failed: {message}", _arg_user(args))
        raise HelperFailed(message)
    if not res.get("ok"):
        message = res.get("error", "failed")
        from .webhook import notify_error
        notify_error(f"{verb} failed: {message}", _arg_user(args))
        raise HelperFailed(message)
    return res


def create(name, user, password, desktop="mate", geometry="1366x768"):
    short = settings.load()["allow_short_passwords"]
    args = ["--name", name, "--user", user, "--desktop", desktop, "--geometry", geometry]
    return call("admin", "create", *args, *(["--allow-short-password"] if short else []), stdin=password + "\n")


def autostart_config(user):
    saved = settings.load()["autostart"].get(user, {})
    out = {}
    for app_id, _label, cmd, delay in APPS:
        s = saved.get(app_id, {})
        out[app_id] = {"enabled": bool(s.get("enabled", False)), "command": cmd,
                       "delay": int(s.get("delay", delay))}
    return out


def save_autostart(user, app_id, **values):
    values.pop("command", None)
    st = settings.load()
    entry = st["autostart"].setdefault(user, {}).setdefault(app_id, {})
    entry.update({k: v for k, v in values.items() if k in ("enabled", "delay")})
    settings.save(st)


def push_autostart(user):
    """Write this session's startup apps into its account (done before every start)."""
    apps = [{"id": i, "command": c["command"].strip(), "delay": c["delay"]}
            for i, c in autostart_config(user).items() if c["enabled"] and c["command"].strip()]
    return call("session", "autostart", "--user", user, stdin=json.dumps({"apps": apps}))


def discrete_amd(root="/sys/class/drm"):
    """True when a discrete AMD GPU is present (vendor 0x1002, VRAM >= 1 GiB).

    APUs report only their small carve-out here, so integrated graphics do not
    enable the Cordial software-rendering option.
    """
    for card in sorted(glob.glob(os.path.join(root, "card[0-9]*"))):
        try:
            with open(os.path.join(card, "device", "vendor")) as f:
                vendor = f.read().strip()
            with open(os.path.join(card, "device", "mem_info_vram_total")) as f:
                vram = int(f.read().strip())
        except (OSError, ValueError):
            continue
        if vendor == "0x1002" and vram >= 1 << 30:
            return True
    return False


def gpu_mode(user):
    return settings.load().get("gpu", {}).get(user, "auto")


def set_gpu_mode(user, mode):
    st = settings.load()
    st.setdefault("gpu", {})[user] = mode
    settings.save(st)


def set_tigervnc_choice(mode):
    # Admin role: /etc/rerdp/tigervnc is system-wide, so changing it needs admin auth.
    return call("admin", "set-camera", "--mode", mode)


def collect_logs():
    return call("session", "logs").get("text", "")


def game_gpu(user):
    """Which GPU games inside the session should use: 'auto' or a render node."""
    return settings.load().get("game_gpu", {}).get(user, "auto")


def set_game_gpu(user, mode):
    st = settings.load()
    st.setdefault("game_gpu", {})[user] = mode
    settings.save(st)


def render_nodes():
    """[(path, label)] for the GPUs this computer exposes, e.g. ('/dev/dri/renderD129', 'renderD129 (nvidia)')."""
    out = []
    for path in sorted(glob.glob("/dev/dri/renderD*")):
        name = os.path.basename(path)
        try:
            driver = os.path.basename(os.readlink(f"/sys/class/drm/{name}/device/driver"))
        except OSError:
            driver = "unknown driver"
        out.append((path, f"{name} ({driver})"))
    return out


def gpu_display_name(path):
    """Short GPU name for a render node, e.g. RTX 4070, or Software / Auto."""
    if not path or path == "auto":
        return "Auto"
    if path == "off":
        return "Software"
    node = os.path.basename(str(path))
    try:
        bdf = os.path.basename(os.path.realpath(f"/sys/class/drm/{node}/device"))
        text = subprocess.run(["lspci", "-s", bdf, "-mm"], capture_output=True, text=True,
                              timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        text = ""
    import re as _re
    names = _re.findall(r'"([^"]*)"', text)
    name = names[2] if len(names) > 2 else ""
    if "[" in name and "]" in name:
        name = name[name.index("[") + 1:name.index("]")]
    for prefix in ("GeForce ", "Radeon ", "AMD ", "NVIDIA "):
        if name.startswith(prefix):
            name = name[len(prefix):]
    if not name:
        try:
            driver = os.path.basename(os.readlink(f"/sys/class/drm/{node}/device/driver"))
        except OSError:
            driver = ""
        name = {"nvidia": "NVIDIA", "amdgpu": "AMD", "radeon": "AMD"}.get(driver, driver or "GPU")
    return name


def card_gpu_label(user):
    """GPU a session card shows: the real card, never Auto or Software when a card exists."""
    for value in (game_gpu(user), gpu_mode(user)):
        if value and value not in ("auto", "off"):
            return gpu_display_name(value)
    rec = recommended_gpu()
    return gpu_display_name(rec) if rec else "Software"


def game_gpu_choices(nodes=None, rec=None):
    """Unique GPU options: Automatic, Recommended, then each other render node once."""
    nodes = render_nodes() if nodes is None else list(nodes)
    rec = recommended_gpu() if rec is None else rec
    modes, labels = ["auto"], ["Automatic"]
    if rec:
        rec_label = next((lab for path, lab in nodes if path == rec), rec)
        friendly = ("NVIDIA" if "(nvidia)" in rec_label else
                    "AMD" if "amd" in rec_label or "radeon" in rec_label else rec_label)
        modes.append(rec)
        labels.append(f"Recommended ({friendly})")
    for path, label in nodes:
        if path == rec:
            continue
        modes.append(path)
        labels.append(label)
    return modes, labels


def recommended_gpu():
    """Render node this computer should use for games: NVIDIA first, then AMD, else the first one."""
    nodes = render_nodes()
    for match in ("(nvidia)", "(amdgpu)", "(radeon)"):
        for path, label in nodes:
            if match in label:
                return path
    return nodes[0][0] if nodes else None


def start(user, auto_restarted=False):
    push_autostart(user)
    args = ["session", "start", "--user", user, "--gpu", gpu_mode(user),
            "--game-gpu", game_gpu(user)]
    if settings.load().get("block_notifications"):
        args.append("--block-notifications")
    if settings.load().get("nvidia_fast_present"):
        args.append("--nvidia-fast-present")
    if auto_restarted and settings.load().get("revo_f1_after_restart"):
        args.append("--revo-f1")
    result = call(*args)
    from .webhook import ensure_monitor
    ensure_monitor()
    return result


def stop(user):
    from .webhook import intentional_stop
    intentional_stop(user)
    result = call("session", "stop", "--user", user)
    from .portals import schedule_recovery
    schedule_recovery()
    return result


def set_geometry(user, geometry):
    return call("session", "set-geometry", "--user", user, "--geometry", geometry)


def diagnose_session(user):
    return call("session", "diagnose", "--user", user)


def rename_session(user, name):
    return call("session", "rename", "--user", user, "--name", name)


def set_desktop(user, desktop):
    V.desktop(desktop)
    return call("session", "set-desktop", "--user", user, "--desktop", desktop)


def save_viewer_log(user, output):
    if not settings.logging_enabled() or not output:
        return None
    return call("session", "viewer-log", "--user", user, stdin=output[-16 * 1024:])


def delete(user):
    from .webhook import intentional_stop
    intentional_stop(user)
    result = call("admin", "delete", "--user", user, "--confirm")
    from .portals import schedule_recovery
    schedule_recovery()
    return result


def update(archive_path):
    return call("admin", "update", "--archive", os.path.abspath(archive_path))


def rollback():
    return call("admin", "rollback")


CLIPBOARD_OFF = ["-AcceptClipboard=0", "-SendClipboard=0", "-SetPrimary=0", "-SendPrimary=0"]


def clipboard_enabled(user):
    # Shared clipboard is on unless the user turned it off for this session.
    return bool(settings.load()["clipboard"].get(user, True))


def open_viewer(user, clipboard=None, capture_errors=False):
    """Open a viewer window for a running session. Closing the window does not stop the session."""
    sock = sock_path(user)
    if not (probe(sock) or probe_rfb(sock)):
        raise HelperFailed("the session is not running")
    if clipboard is None:
        clipboard = clipboard_enabled(user)
    cam = camera.status()
    exe = [cam["viewer"], "-RelativePointer=1"] if cam["active"] else ["vncviewer"]
    args = [*exe, "-Shared", "-SecurityTypes=None", "-PointerEventInterval=8", "-RemoteResize=0",
            *(["-ReconnectOnError=0", "-AlertOnFatalError=0"] if capture_errors else []),
            *([] if clipboard else CLIPBOARD_OFF), sock]
    return subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE if capture_errors else subprocess.DEVNULL, text=capture_errors,
                            start_new_session=True)
