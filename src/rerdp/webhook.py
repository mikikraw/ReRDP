"""Private Discord configuration and a session-scoped, unprivileged monitor."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
import fcntl
import glob
import io
import json
import math
import os
import platform
import re
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

DEFAULTS = {
    "enabled": False, "url": "", "user_id": "", "ping_errors": False,
    "usage_enabled": False, "errors_enabled": False, "logs_enabled": False,
    "interval_minutes": 15, "align_clock": False,
}


def config(value):
    value = value if isinstance(value, dict) else {}
    out = dict(DEFAULTS)
    for key, default in DEFAULTS.items():
        item = value.get(key, default)
        if isinstance(default, bool):
            out[key] = item is True
        elif isinstance(default, int):
            out[key] = item if type(item) is int and 1 <= item <= 10080 else default
        elif isinstance(item, str):
            out[key] = item[:512]
    return out


def validate_url(value):
    parsed = urllib.parse.urlsplit(value)
    if (parsed.scheme != "https" or parsed.netloc != "discord.com"
            or parsed.query or parsed.fragment
            or not re.fullmatch(r"/api(?:/v\d+)?/webhooks/\d{17,20}/[A-Za-z0-9._-]{30,200}", parsed.path)):
        raise ValueError("Enter a current Discord HTTPS webhook URL (discord.com).")
    return value


def validate_user_id(value):
    if value and not re.fullmatch(r"\d{17,20}", value):
        raise ValueError("Discord user ID must be 17–20 digits, or blank.")
    return value


def safe_detail(value):
    return re.sub(r"https?://\S+", "[URL redacted]", str(value)).replace("\x00", "")[:1200]


LOG_DIR = "/var/log/rerdp"
LOG_TAIL = 200_000
MAX_ATTACHMENT = 7 * 1024 * 1024


def _tail(path, limit=LOG_TAIL):
    """Last `limit` bytes of a log, decoded even when a write was cut mid-line."""
    with open(path, "rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        stream.seek(max(0, size - limit))
        return stream.read().decode("utf-8", "replace")


def scrub(text, user=""):
    """Remove what identifies the account or the machine: names, paths, secrets, addresses."""
    if user:
        text = re.sub(rf"\b{re.escape(str(user))}\b", "session", text)
    host = socket.gethostname()
    if host:
        text = text.replace(host, "host")
    text = re.sub(r"/home/[^/\s\"']+", "/home/session", text)
    text = re.sub(r"(?i)\b(cookie|set-cookie|authorization|auth[_-]?ticket|token|password|robloxsession)\b"
                  r"(\s*[:=]\s*)(\S+)", r"\1\2[removed]", text)
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[email]", text)
    text = re.sub(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "[uuid]", text,
                  flags=re.IGNORECASE)
    text = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "[ip]", text)
    text = re.sub(r"\b[0-9a-fA-F]{32,}\b", "[hash]", text)
    text = re.sub(r"\b\d{17,20}\b", "[id]", text)
    return text


LOG_NOISE = (
    "Window manager warning: Failed to load theme ",
    "Window manager warning: Buggy client sent a _NET_ACTIVE_WINDOW",
    "Window manager warning: meta_window_activate called by a pager",
    "Fontconfig warning: using without calling FcInit()",
    "Could not open RFKILL control device",
)


def _upload_text(text):
    """Drop known harmless desktop noise so uploaded logs stay readable."""
    lines = [line for line in text.splitlines() if not any(noise in line for noise in LOG_NOISE)]
    return "\n".join(lines) + ("\n" if lines else "")


def logs_attachment(user):
    """Scrubbed log bundle for one session, or None when there is nothing to send."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", str(user)):
        return None
    folder = os.path.join(LOG_DIR, str(user))
    parts = []
    present, missing = [], []
    for name in ("session.log", "session.log.1", "viewer.log", "viewer.log.1",
                 "cordial.log", "cordial.log.1", "revo.log", "revo.log.1"):
        path = os.path.join(folder, name)
        try:
            if os.path.getsize(path) == 0:
                missing.append(name)
                continue
            parts.append((name, _upload_text(scrub(_tail(path), user))))
            present.append(name)
        except OSError:
            missing.append(name)
    if not parts:
        return None
    from . import __display_version__, log_alias
    try:
        from . import settings
        state = settings.load()
        gpu = state.get("gpu", {}).get(str(user), "auto")
        game_gpu = state.get("game_gpu", {}).get(str(user), "auto")
        mode = "software" if gpu == "off" else ("hardware" if gpu not in ("", "auto") else "auto")
        game_mode = "auto" if game_gpu in ("", "auto") else "hardware"
    except Exception:
        mode = game_mode = "unknown"
    info = (f"ReRDP {__display_version__}\nsession {log_alias.session_label(user)}\n"
            f"kernel {platform.release()}\ngraphics {mode}\ngames_gpu {game_mode}\n"
            f"included_logs: {', '.join(present)}\n"
            f"missing_logs: {', '.join(missing) or 'none'}\n"
            f"usage:\n{usage_info()}\n")
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, text in [("info.txt", info), *parts]:
            data = text.encode()
            header = tarfile.TarInfo(name)
            header.size = len(data)
            header.mtime = 0
            tar.addfile(header, io.BytesIO(data))
    blob = buffer.getvalue()
    return ("rerdp-logs.tar.gz", blob) if len(blob) <= MAX_ATTACHMENT else None


def payload(title, description, cfg, error=False):
    result = {
        "embeds": [{"title": title[:200], "description": safe_detail(description)[:3500],
                    "color": 0xe01b24 if error else 0x3584e4}],
        "allowed_mentions": {"parse": []},
    }
    if error and cfg.get("ping_errors") and re.fullmatch(r"\d{17,20}", cfg.get("user_id", "")):
        result["content"] = f"<@{cfg['user_id']}>"
        result["allowed_mentions"]["users"] = [cfg["user_id"]]
    return result


def next_boundary(wall, minutes):
    now = datetime.fromtimestamp(wall)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    slot = (now.hour * 60 + now.minute) // minutes + 1
    boundary = (midnight + timedelta(minutes=slot * minutes)).timestamp()
    while boundary <= wall:
        slot += 1
        boundary = (midnight + timedelta(minutes=slot * minutes)).timestamp()
    return boundary


class Schedule:
    def __init__(self, minutes, aligned, wall, mono):
        self.minutes, self.aligned = minutes, aligned
        self.advance(wall, mono)

    def advance(self, wall, mono):
        self.wall = next_boundary(wall, self.minutes) if self.aligned else None
        self.mono = mono + self.minutes * 60

    def ready(self, wall, mono):
        return wall >= self.wall if self.aligned else mono >= self.mono


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class Delivery:
    status: str
    retry_after: float = 0
    queued: bool = False


def deliver(url, body, attachment=None, validate=None):
    """Return a non-secret result; never propagate HTTP exceptions containing URLs."""
    try:
        (validate or validate_url)(url)
        if attachment:
            filename, blob = attachment
            boundary = "rerdp" + uuid.uuid4().hex
            edge = b"--" + boundary.encode()
            data = b"".join((
                edge + b'\r\nContent-Disposition: form-data; name="payload_json"\r\n\r\n'
                + json.dumps(body).encode() + b"\r\n",
                edge + b'\r\nContent-Disposition: form-data; name="files[0]"; filename="'
                + filename.encode() + b'"\r\nContent-Type: application/gzip\r\n\r\n' + blob + b"\r\n",
                edge + b"--\r\n"))
            content_type = "multipart/form-data; boundary=" + boundary
        else:
            data = json.dumps(body).encode()
            content_type = "application/json"
        request = urllib.request.Request(
            url, data=data, method="POST",
            headers={"Content-Type": content_type, "User-Agent": "ReRDP-Webhook/1"})
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=8) as response:
            return Delivery("ok" if 200 <= response.status < 300 else "failed", 300)
    except urllib.error.HTTPError as error:
        try:
            if error.code == 429:
                try:
                    delay = float(json.loads(error.read(4096)).get("retry_after", 30))
                    delay = delay if math.isfinite(delay) else 30
                except (ValueError, TypeError, AttributeError):
                    delay = 30
                return Delivery("retry", max(5, min(3600, delay)))
            return Delivery("retry" if error.code >= 500 else "failed", 60 if error.code >= 500 else 300)
        finally:
            error.close()
    except (OSError, ValueError, urllib.error.URLError):
        return Delivery("retry", 60)


def event_path():
    from . import settings
    return os.path.join(os.path.dirname(settings.PATH), "webhook-events.json")


def _private_lock(path):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    os.fchmod(fd, 0o600)
    return os.fdopen(fd, "a+")


def _event_update(change):
    path = event_path()
    with _private_lock(path + ".lock") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with open(path) as stream:
                data = json.loads(stream.read(256 * 1024))
            if not isinstance(data, list):
                data = []
            data = [item for item in data if isinstance(item, dict) and "id" in item]
        except (OSError, ValueError):
            data = []
        data = change(data)[-100:]
        fd, tmp = tempfile.mkstemp(prefix=".webhook-events-", dir=os.path.dirname(path))
        try:
            with os.fdopen(fd, "w") as stream:
                json.dump(data, stream)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return data


def queue_event(kind, user, detail):
    item = {"id": uuid.uuid4().hex, "time": time.time(), "kind": kind,
            "user": str(user)[:64], "detail": safe_detail(detail)}
    _event_update(lambda data: [*data, item])


def events():
    return _event_update(lambda data: data)


def acknowledge(ids):
    ids = set(ids)
    _event_update(lambda data: [item for item in data if item["id"] not in ids])


def notify_error(detail, user=""):
    from . import settings
    cfg = settings.load()["webhook"]
    if (cfg["enabled"] and cfg["errors_enabled"]) or cfg["logs_enabled"]:
        try:
            if cfg["enabled"] and cfg["errors_enabled"]:
                queue_event("error", user, detail)
            if cfg["logs_enabled"]:
                queue_event("diag-error", user, detail)
            ensure_monitor()
        except (OSError, ValueError):
            pass


def intentional_stop(user):
    from . import settings
    cfg = settings.load()["webhook"]
    if cfg["enabled"] and cfg["errors_enabled"]:
        try:
            queue_event("stop", user, "")
        except (OSError, ValueError):
            pass


def notify_recovery(user, detail, failed=False):
    """Recovery notices follow the master webhook switch, independently of error reports."""
    from . import settings
    if settings.load()["webhook"]["enabled"]:
        try:
            queue_event("recovery-failed" if failed else "recovery", user, detail)
            ensure_monitor()
        except (OSError, ValueError):
            pass


class Health:
    def __init__(self):
        self.running, self.failures, self.alerted = {}, {}, set()

    def update(self, sessions, checks, expected=()):
        running = {s["username"]: s for s in sessions if s["running"]}
        errors = []
        for user, session in self.running.items():
            if user not in running and user not in expected:
                errors.append((user, f"Session {session['name']} stopped unexpectedly."))
        for user, session in running.items():
            if user not in checks:
                continue
            if checks[user]:
                self.failures.pop(user, None)
                self.alerted.discard(user)
            else:
                self.failures[user] = self.failures.get(user, 0) + 1
                if self.failures[user] >= 3 and user not in self.alerted:
                    errors.append((user, f"Session {session['name']}: VNC server repeatedly did not respond. "
                                   "The desktop may be unresponsive; this does not prove a game is frozen."))
                    self.alerted.add(user)
        self.running = running
        self.failures = {u: n for u, n in self.failures.items() if u in running}
        self.alerted.intersection_update(running)
        return errors


def cpu_temperature():
    values = []
    candidates = []
    for root in glob.glob("/sys/class/hwmon/hwmon*"):
        try:
            with open(root + "/name") as stream:
                name = stream.read().strip().lower()
            if name in ("coretemp", "k10temp", "zenpower", "cpu_thermal"):
                candidates.extend(glob.glob(root + "/temp*_input"))
        except OSError:
            pass
    for root in glob.glob("/sys/class/thermal/thermal_zone*"):
        try:
            with open(root + "/type") as stream:
                name = stream.read().strip().lower()
            if "cpu" in name or name == "x86_pkg_temp":
                candidates.append(root + "/temp")
        except OSError:
            pass
    for path in candidates:
        try:
            with open(path) as stream:
                value = float(stream.read()) / 1000
            if 0 < value < 150:
                values.append(value)
        except (OSError, ValueError):
            pass
    return f"{max(values):.1f} °C" if values else "unavailable"


def usage_info(delay=0.2):
    """Snapshot for uploaded logs, with session names replaced by log labels."""
    try:
        from . import client, log_alias
        sessions = client.sessions()
        clean = [dict(s, name=log_alias.session_label(s.get("username", ""))) for s in sessions]
        running = [s for s in clean if s.get("running")]
        if not running:
            return usage_snapshot(clean)[0]
        _, sample = usage_snapshot(clean)
        time.sleep(delay)
        return usage_snapshot(clean, sample)[0]
    except Exception:
        return "unavailable"


def usage_snapshot(sessions, previous=None):
    from . import client, diagnose
    running = [s for s in sessions if s["running"]]
    processes = client._read_process_snapshot({s["uid"] for s in running if "uid" in s})
    now = time.monotonic()
    gpu = client.gpu_usage()
    total, sample = client.calculate_session_usage(running, processes, previous, now=now, gpu=gpu)
    cpu = total["cpu_percent"]
    lines = [f"Running sessions: {len(running)}",
             f"Session CPU: {'sampling' if cpu is None else f'{cpu:.1f}%'}",
             f"Session private RAM: {client.format_memory(total['memory_bytes'])}",
             f"CPU temperature: {cpu_temperature()}"]
    if gpu:
        lines.append(f"GPU: {gpu['gpu_percent']:.0f}%")
        if gpu.get("vram_total"):
            lines.append(f"VRAM: {client.format_memory(gpu.get('vram_used', 0))}"
                         f" / {client.format_memory(gpu['vram_total'])}")
    try:
        with open("/proc/meminfo") as stream:
            mem = {p[0].rstrip(":"): int(p[1]) * 1024 for line in stream if len(p := line.split()) >= 2}
        lines.append(f"System RAM: {client.format_memory(mem['MemTotal'] - mem['MemAvailable'])}"
                     f" / {client.format_memory(mem['MemTotal'])}")
    except (OSError, ValueError, KeyError):
        lines.append("System RAM: unavailable")
    for session in running[:20]:
        one, _ = client.calculate_session_usage([session], processes, previous, now=now, gpu=gpu)
        cpu = one["cpu_percent"]
        uptime = one["runtime_seconds"].get(session["username"])
        line = (f"{session['name']}: CPU {'sampling' if cpu is None else f'{cpu:.1f}%'}, "
                f"RAM {client.format_memory(one['memory_bytes'])}, "
                f"uptime {client.format_runtime(uptime) if uptime is not None else 'unavailable'}")
        entry = one["per_session"].get(session["username"]) or {}
        if entry.get("gpu_percent") is not None:
            line += f", GPU {entry['gpu_percent']:.0f}%"
        if entry.get("vram_bytes"):
            line += f", VRAM {client.format_memory(entry['vram_bytes'])}"
        fps = diagnose.cordial_fps(session["username"])
        if fps is not None:
            line += f", FPS {fps}"
        lines.append(line)
    if len(running) > 20:
        lines.append(f"… and {len(running) - 20} more sessions (included in totals).")
    return "\n".join(lines), sample


def check_sessions(sessions):
    from . import client
    from .registry import probe_rfb
    running = [s for s in sessions if s["running"]]
    def check(session):
        user = session["username"]
        return user, probe_rfb(client.sock_path(user), timeout=1)
    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(pool.map(check, running))


class Monitor:
    def __init__(self, sender=None, checker=None, sampler=None):
        self.send = sender or deliver
        self.check = checker or check_sessions
        self.sample = sampler or usage_snapshot
        self.health = Health()
        self.schedule = None
        self.signature = None
        self.previous = None
        self.expected, self.recent = {}, {}
        self.next_health = self.next_attempt = self.next_diag = self.next_outbox = 0
        self.outbox_wait = 60
        self.idle_since = None
        self.last_logs = 0

    def step(self, sessions, cfg, wall, mono):
        anonymous = bool(cfg.get("logs_enabled"))
        if not cfg["enabled"] and not anonymous:
            acknowledge([e["id"] for e in events()])
            return False
        if cfg["enabled"]:
            try:
                validate_url(cfg["url"])
            except ValueError:
                return False
        running = any(s["running"] for s in sessions)
        pending_reports = 0
        if cfg.get("logs_enabled"):
            from . import report
            if report.configured():
                pending_reports = report.pending_count()
                if pending_reports and mono >= self.next_outbox:
                    sent, wait = report.flush_pending(limit=5)
                    pending_reports = report.pending_count()
                    if pending_reports:
                        self.outbox_wait = 300 if wait >= 300 else min(1800, max(60, self.outbox_wait * 2))
                        self.next_outbox = mono + self.outbox_wait
                    else:
                        self.outbox_wait = 60
                        self.next_outbox = mono + (5 if sent else 60)
        self.idle_since = None if running else (mono if self.idle_since is None else self.idle_since)
        if cfg.get("logs_enabled") and running:
            if not self.last_logs:
                self.last_logs = mono
            elif mono - self.last_logs >= 600:
                self.last_logs = mono
                from . import report
                if report.configured():
                    for session in [s for s in sessions if s["running"]][:8]:
                        try:
                            report.send(session["username"], kind="periodic")
                        except (OSError, ValueError):
                            pass
        pending = events()
        expired = [e["id"] for e in pending
                   if e.get("kind") != "diag-error" and wall - e.get("time", 0) > 600]
        diagnostics = [e for e in pending if e.get("kind") == "diag-error"]
        if not cfg.get("logs_enabled"):
            expired.extend(e["id"] for e in diagnostics)
            diagnostics = []
        if diagnostics and mono >= self.next_diag:
            from . import report
            event = diagnostics[0]
            try:
                sent = report.send(event.get("user", ""), kind="error",
                                   detail=event.get("detail", ""))
            except (OSError, ValueError):
                sent = None
            if sent is None:
                expired.append(event["id"])
            elif sent.status == "ok" or getattr(sent, "queued", False):
                acknowledge([event["id"]])
                self.next_diag = mono + 5
            else:
                self.next_diag = mono + max(5, sent.retry_after)
        pending = [e for e in pending if e.get("kind") != "diag-error"]
        for event in pending:
            if event.get("kind") == "stop" and wall - event.get("time", 0) < 120:
                self.expected[event["user"]] = event["time"] + 120
                expired.append(event["id"])
        self.expected = {u: end for u, end in self.expected.items() if end > wall}
        if cfg["errors_enabled"]:
            checks = self.check(sessions) if mono >= self.next_health else {}
            if mono >= self.next_health:
                self.next_health = mono + 30
            for user, detail in self.health.update(sessions, checks, self.expected):
                queue_event("error", user, detail)
        else:
            expired.extend(e["id"] for e in pending if e.get("kind") == "error")
        acknowledge(expired)
        pending = [e for e in events() if e.get("kind") in ("error", "recovery", "recovery-failed")]
        self.recent = {key: end for key, end in self.recent.items() if end > mono}
        duplicate = [e["id"] for e in pending if (e.get("user"), e.get("detail")) in self.recent]
        acknowledge(duplicate)
        pending = [e for e in pending if e["id"] not in duplicate]
        signature = (cfg["usage_enabled"], cfg["interval_minutes"], cfg["align_clock"])
        if signature != self.signature:
            self.signature = signature
            self.schedule = Schedule(cfg["interval_minutes"], cfg["align_clock"], wall, mono)
        description = ""
        result = None
        if cfg["enabled"] and running and cfg["usage_enabled"]:
            description, self.previous = self.sample(sessions, self.previous)
        if cfg["enabled"] and mono >= self.next_attempt:
            if pending:
                event = pending[0]
                recovery = event.get("kind", "").startswith("recovery")
                title = "ReRDP recovery" if recovery else "ReRDP error"
                message = payload(title, event["detail"], cfg, error=event.get("kind") != "recovery")
                if cfg.get("logs_enabled") and event.get("user"):
                    try:
                        from . import report
                        report.send(event["user"], kind="error", detail=event.get("detail", ""))
                    except (OSError, ValueError):
                        pass
                result = self.send(cfg["url"], message)
                if result.status == "ok":
                    acknowledge([event["id"]])
                    self.recent[(event.get("user"), event.get("detail"))] = mono + 300
            elif running and cfg["usage_enabled"] and self.schedule.ready(wall, mono):
                result = self.send(cfg["url"], payload("ReRDP usage report", description, cfg))
                if result.status == "ok":
                    self.schedule.advance(wall, mono)
            else:
                result = None
            if result is not None:
                self.next_attempt = mono + (5 if result.status == "ok" else max(5, result.retry_after))
        return running or (bool(pending) and mono - self.idle_since < 60) or pending_reports > 0


def _monitor_lock():
    from . import settings
    return _private_lock(os.path.join(os.path.dirname(settings.PATH), "webhook-monitor.lock"))


def ensure_monitor():
    """Start at most one detached worker, without putting secrets in argv."""
    from . import client, settings, report
    try:
        cfg = settings.load()["webhook"]
        if not cfg["enabled"] and not cfg["logs_enabled"]:
            return
        pending_reports = report.pending_count() if cfg["logs_enabled"] else 0
        if cfg["enabled"] and not cfg["logs_enabled"]:
            if not (cfg["usage_enabled"] or cfg["errors_enabled"] or events()):
                return
        if cfg["enabled"]:
            validate_url(cfg["url"])
        if not any(s["running"] for s in client.sessions()) and not events() and not pending_reports:
            return
        with _monitor_lock() as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
        code = ("import sys; sys.path.insert(0, sys.argv[1]); "
                "from rerdp.webhook import monitor; monitor(sys.argv[2])")
        subprocess.Popen(
            [sys.executable, "-I", "-c", code, os.path.dirname(os.path.dirname(__file__)), settings.PATH],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True, close_fds=True)
    except (OSError, ValueError):
        pass


def monitor(settings_path):
    from . import client, settings, report
    settings.PATH = os.path.abspath(settings_path)
    with _monitor_lock() as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        worker = Monitor()
        failures = 0
        while True:
            try:
                cfg = settings.load()["webhook"]
                if not cfg["enabled"] and not cfg["logs_enabled"]:
                    return
                if cfg["enabled"] and not cfg["logs_enabled"] and not (
                        cfg["usage_enabled"] or cfg["errors_enabled"] or events()):
                    return
                if not worker.step(client.sessions(), cfg, time.time(), time.monotonic()):
                    return
                failures = 0
            except (OSError, ValueError, KeyError, TypeError):
                failures += 1
                if failures >= 3:
                    return
            time.sleep(5)
