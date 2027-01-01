"""Anonymous log and error upload to the ReRDP developer.

The endpoint is a Cloudflare Worker that stores each scrubbed upload and serves
recent reports to the owner behind an admin token. It is not a chat webhook.
"""
import base64
import hashlib
import json
import os
import shutil
import socket
import ssl
import time
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid

from . import log_alias, webhook

# The upload token is not in the repository. Release builds put it in this untracked file.
TOKEN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "ingest-token")


def _ingest_token(path=TOKEN_FILE):
    try:
        with open(path, encoding="utf-8") as stream:
            return stream.read().strip()
    except OSError:
        return ""


INGEST_TOKEN = _ingest_token()
# Cloudflare Worker endpoint. Empty means anonymous reporting is disabled, as in builds without a token.
ENDPOINT = "https://rerdp-logs.krawiecmiki.workers.dev/report" if INGEST_TOKEN else ""

FIELDS = {"subject": "ReRDP anonymous diagnostics", "logs": "logs.tar.gz"}
MAX_PENDING = 100
MAX_PENDING_BYTES = 200 * 1024 * 1024
INSTALL_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")
CONTACT_SAFE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".txt", ".log", ".json"}
CONTACT_MAX_FILES = 3
CONTACT_MAX_FILE = 2 * 1024 * 1024
CONTACT_MAX_TOTAL = 6 * 1024 * 1024


class UploadError(ValueError):
    """Server rejected the upload with a message and HTTP status."""
    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


def network_error(error):
    """What actually went wrong, so a slow upload is not reported as having no internet."""
    reason = getattr(error, "reason", error)
    if isinstance(reason, TimeoutError):
        return "the connection timed out. Your connection or the server is slow; try again, with fewer attachments if you added any"
    if isinstance(reason, ssl.SSLError):
        return f"the secure connection failed ({reason}). Check this computer's date and time"
    if isinstance(reason, socket.gaierror):
        return "could not find the server. Check your internet connection"
    return f"could not reach the server ({reason})"


def install_id():
    """Stable anonymous id for counting unique and active users, never a personal id."""
    from . import settings
    state = settings.load()
    value = state.get("install_id")
    if not isinstance(value, str) or not INSTALL_RE.fullmatch(value):
        # From the machine, not random: a reset or unsavable settings file must not count one person again.
        value = hashlib.sha256(f"install:{log_alias.fingerprint()}".encode()).hexdigest()[:32]
        state["install_id"] = value
        try:
            settings.save(state)
        except OSError:
            pass
    return value


def validate(value):
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme != "https" or not parsed.netloc or parsed.hostname in ("localhost", "127.0.0.1"):
        raise ValueError("the anonymous report endpoint must be an https address")
    return value


def configured():
    return bool(ENDPOINT)


def contact_attachment(name, data):
    """Validate one contact form attachment; returns (safe_name, bytes)."""
    base = os.path.basename(str(name or ""))
    ext = os.path.splitext(base)[1].lower()
    if not base or ext not in CONTACT_SAFE_EXT:
        raise ValueError("unsupported file type: " + (base or "unnamed"))
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValueError("empty file: " + base)
    if len(data) > CONTACT_MAX_FILE:
        raise ValueError("file is larger than 2 MB: " + base)
    safe = re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip(" .")[:80] or ("file" + ext)
    return safe, bytes(data)


def _field(edge, name, value):
    return (edge + b'\r\nContent-Disposition: form-data; name="' + name.encode() + b'"\r\n\r\n'
            + str(value).encode() + b"\r\n")


def _form(url, summary, attachment, kind="periodic", detail="", token="", install="",
          alias="", fingerprint="", aliases="", session="", extra_fields=None, files=None):
    boundary = "rerdp" + uuid.uuid4().hex
    edge = b"--" + boundary.encode()
    fields = [("subject", FIELDS["subject"]), ("message", summary), ("kind", kind),
              ("detail", detail), ("install", install), ("alias", alias),
              ("fingerprint", fingerprint), ("aliases", aliases), ("session", session)]
    for name, value in (extra_fields or {}).items():
        fields.append((name, value))
    parts = [_field(edge, name, value) for name, value in fields if value is not None]
    if attachment:
        filename, blob = attachment
        parts.append(edge + b'\r\nContent-Disposition: form-data; name="logs"; filename="'
                     + filename.encode() + b'"\r\nContent-Type: application/gzip\r\n\r\n' + blob + b"\r\n")
    for name, blob in files or ():
        filename = os.path.basename(str(name)).replace('"', "_")
        parts.append(edge + b'\r\nContent-Disposition: form-data; name="files"; filename="'
                     + filename.encode() + b'"\r\nContent-Type: application/octet-stream\r\n\r\n'
                     + blob + b"\r\n")
    parts.append(edge + b"--\r\n")
    headers = {"Content-Type": "multipart/form-data; boundary=" + boundary,
               "User-Agent": "ReRDP-Report/1"}
    if token:
        headers["X-ReRDP-Token"] = token
    body = b"".join(parts)
    request = urllib.request.Request(url, data=body, method="POST", headers=headers)
    # The timeout covers sending the whole body, so large logs need longer: allow for 50 KB/s.
    timeout = 20 + len(body) // 50_000
    try:
        with urllib.request.build_opener(webhook.NoRedirect()).open(request, timeout=timeout) as response:
            result = webhook.Delivery("ok" if 200 <= response.status < 300 else "failed")
            try:
                body = response.read(64 * 1024)
                if isinstance(body, bytes) and body:
                    data = json.loads(body.decode("utf-8", "replace"))
                    if isinstance(data, dict) and log_alias.valid(data.get("alias", "")):
                        log_alias.remember(data["alias"])
            except (OSError, ValueError, AttributeError, TypeError):
                pass
            return result
    except urllib.error.HTTPError as error:
        message = None
        try:
            body = error.read(64 * 1024)
            if body:
                data = json.loads(body.decode("utf-8", "replace"))
                if isinstance(data, dict) and data.get("error"):
                    message = str(data["error"])[:300]
        except (OSError, ValueError, AttributeError, TypeError):
            pass
        raise UploadError(message or f"server error (HTTP {error.code})", error.code) from None


def pending_dir():
    from . import settings
    return os.path.join(os.path.dirname(settings.PATH), "pending-reports")


def pending_count():
    try:
        return len([name for name in os.listdir(pending_dir()) if name.endswith(".json")])
    except OSError:
        return 0


def clear_pending():
    shutil.rmtree(pending_dir(), ignore_errors=True)


def _prune_pending(folder):
    try:
        files = sorted((os.path.join(folder, name) for name in os.listdir(folder)
                        if name.endswith(".json")), key=lambda path: os.path.getmtime(path))
    except OSError:
        return
    while len(files) >= MAX_PENDING:
        oldest = files.pop(0)
        try:
            os.unlink(oldest)
        except OSError:
            break
    total = 0
    sizes = []
    for path in files:
        try:
            sizes.append((path, os.path.getsize(path)))
            total += sizes[-1][1]
        except OSError:
            pass
    while total > MAX_PENDING_BYTES and sizes:
        path, size = sizes.pop(0)
        try:
            os.unlink(path)
            total -= size
        except OSError:
            break


def _enqueue(summary, attachment, kind, detail, install, alias, fingerprint, aliases, session):
    folder = pending_dir()
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        os.chmod(folder, 0o700)
        _prune_pending(folder)
        record = {
            "time": time.time(), "summary": summary, "kind": kind, "detail": detail,
            "install": install, "alias": alias, "fingerprint": fingerprint,
            "aliases": aliases, "session": session, "attachment": None,
        }
        if attachment:
            name, blob = attachment
            record["attachment"] = [name, base64.b64encode(blob).decode("ascii")]
        path = os.path.join(folder, f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:10]}.json")
        tmp = path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as stream:
            json.dump(record, stream)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def _flush_one(path):
    """Try one queued report. Returns (result, retryable)."""
    with open(path, encoding="utf-8") as stream:
        record = json.load(stream)
    attachment = None
    raw = record.get("attachment")
    if raw:
        attachment = (raw[0], base64.b64decode(raw[1]))
    validate(ENDPOINT)
    result = _form(
        ENDPOINT, record["summary"], attachment, kind=record.get("kind", "periodic"),
        detail=record.get("detail", ""), token=INGEST_TOKEN,
        install=record.get("install") or install_id(), alias=record.get("alias", ""),
        fingerprint=record.get("fingerprint", ""), aliases=record.get("aliases", ""),
        session=record.get("session", ""))
    return result


def flush_pending(limit=5):
    """Send queued reports; returns (sent_count, retry_after). Stops on the first temporary failure."""
    if not configured():
        return 0, 0
    folder = pending_dir()
    try:
        paths = sorted((os.path.join(folder, name) for name in os.listdir(folder)
                        if name.endswith(".json")), key=lambda path: os.path.getmtime(path))
    except OSError:
        return 0, 0
    sent = 0
    for path in paths[:max(1, limit)]:
        try:
            validate(ENDPOINT)
            result = _flush_one(path)
        except UploadError as error:
            if 400 <= error.status < 500 and error.status not in (408, 425, 429):
                try:
                    os.unlink(path)
                except OSError:
                    pass
                continue
            return sent, 300 if error.status == 429 else 60
        except (OSError, ValueError, urllib.error.URLError):
            return sent, 60
        if result.status == "ok":
            try:
                os.unlink(path)
            except OSError:
                pass
            sent += 1
        elif getattr(result, "queued", False):
            return sent, 60
        else:
            return sent, max(60, result.retry_after or 60)
    return sent, 0


def send(user, kind="periodic", detail=""):
    """Upload one session's scrubbed logs/error. Returns delivery result or None."""
    if not ENDPOINT:
        return None
    attachment = webhook.logs_attachment(user)
    detail = webhook.scrub(webhook.safe_detail(detail), user) if detail else ""
    if not attachment and not detail:
        return None
    from . import __display_version__
    label = log_alias.session_label(user)
    summary = json.dumps({"re_rdp": __display_version__, "kind": kind,
                          "session": label if attachment else ""})
    install, alias = install_id(), log_alias.current()
    fingerprint, aliases = log_alias.fingerprint(), "\n".join(log_alias.candidates())

    def queued():
        _enqueue(summary, attachment, kind, detail, install, alias, fingerprint, aliases, label)
        return webhook.Delivery("retry", 60, True)

    try:
        validate(ENDPOINT)
        result = _form(ENDPOINT, summary, attachment, kind=kind, detail=detail,
                       token=INGEST_TOKEN, install=install, alias=alias,
                       fingerprint=fingerprint, aliases=aliases, session=label)
        if result.status != "ok":
            return queued()
        return result
    except UploadError as error:
        if 400 <= error.status < 500 and error.status not in (408, 425, 429):
            return webhook.Delivery("failed", 300)
        return queued()
    except ValueError:
        return webhook.Delivery("retry", 60)
    except (OSError, urllib.error.URLError):
        return queued()


def send_contact(kind, subject, detail, discord="", anonymous=False, include_alias=True,
                 include_logs=False, user="", files=None):
    """Send a contact message to the Worker under the contact category."""
    if not ENDPOINT:
        return None
    subject = str(subject or "").strip()[:200]
    detail = str(detail or "").strip()
    if not detail and not files:
        raise ValueError("details are required")
    contact_type = {"bug": "Bug report", "idea": "Update idea", "other": "Other"}.get(kind, kind)
    if contact_type not in ("Bug report", "Update idea", "Other"):
        raise ValueError("invalid contact type")
    if not subject:
        subject = (detail.splitlines()[0].strip()[:80] if detail else contact_type) or contact_type
    discord = "" if anonymous else str(discord or "").strip()[:80]
    if not anonymous and not discord:
        raise ValueError("Discord username is required unless anonymous is checked")
    attachments = []
    total = 0
    for name, data in files or ():
        safe, blob = contact_attachment(name, data)
        total += len(blob)
        if total > CONTACT_MAX_TOTAL:
            raise ValueError("attachments are larger than 6 MB in total")
        attachments.append((safe, blob))
    if len(attachments) > CONTACT_MAX_FILES:
        raise ValueError("attach at most 3 files")
    if contact_type == "Bug report":
        include_logs = True
    logs = webhook.logs_attachment(user) if include_logs and user else None
    from . import __display_version__
    summary = json.dumps({"re_rdp": __display_version__, "kind": "contact",
                          "contact_type": contact_type, "files": len(attachments)})
    extra = {"contact_type": contact_type, "discord": discord,
             "anonymous": "1" if anonymous else "0",
             "include_alias": "1" if include_alias else "0"}
    detail = webhook.scrub(webhook.safe_detail(detail))[:12000]
    try:
        validate(ENDPOINT)
        return _form(ENDPOINT, summary, logs, kind="contact", detail=detail,
                     token=INGEST_TOKEN, install=install_id(),
                     alias=log_alias.current() if include_alias else "",
                     fingerprint=log_alias.fingerprint() if include_alias else "",
                     aliases="\n".join(log_alias.candidates()) if include_alias else "",
                     session="", extra_fields=extra, files=attachments)
    except OSError as error:
        raise UploadError(network_error(error)) from None


RENAME_ENDPOINT = "https://rerdp-logs.krawiecmiki.workers.dev/alias/rename" if INGEST_TOKEN else ""


def rename_alias(new_alias):
    """Ask the Worker to change this machine's log name after server checks."""
    new_alias = str(new_alias or "").strip()
    if not re.fullmatch(r"[A-Za-z]{4,64}", new_alias):
        raise ValueError("new log name must be 4 to 64 letters only")
    if not RENAME_ENDPOINT:
        raise ValueError("this build has no upload token, so log names cannot be changed")
    payload = json.dumps({"fingerprint": log_alias.fingerprint(), "alias": new_alias}).encode()
    request = urllib.request.Request(
        RENAME_ENDPOINT, data=payload, method="POST",
        headers={"Content-Type": "application/json", "X-ReRDP-Token": INGEST_TOKEN,
                 "User-Agent": "ReRDP-Report/1"})
    try:
        with urllib.request.build_opener(webhook.NoRedirect()).open(request, timeout=20) as response:
            data = json.loads(response.read(64 * 1024).decode("utf-8", "replace"))
    except urllib.error.HTTPError as error:
        try:
            data = json.loads(error.read(4096).decode("utf-8", "replace"))
            message = data.get("error") if isinstance(data, dict) else None
        except (OSError, ValueError):
            message = None
        raise ValueError(message or "the log name could not be changed") from None
    except OSError as error:
        raise ValueError(network_error(error)) from None
    except ValueError:
        raise ValueError("the server sent an unreadable answer. Try again later") from None
    alias = data.get("alias") if isinstance(data, dict) else None
    if not isinstance(data, dict) or not data.get("ok") or not log_alias.valid(alias):
        raise ValueError((data or {}).get("error", "the log name could not be changed"))
    log_alias.remember(alias)
    return alias
