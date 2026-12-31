"""Owner-scoped shared Cordial profiles for ReRDP sessions.

Run as root through the restricted profile helper. The library is private to the
desktop owner; a claim mounts exactly one profile into a root-managed view.
"""
import errno
import fcntl
import json
import os
from . import paths
import pwd
import re
import secrets
import shutil
import stat
import subprocess
import time
from pathlib import Path

STORE = Path("/var/lib/rerdp-cordial")
VIEWS = Path("/run/rerdp/cordial")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
LABEL = re.compile(r"[\w .'-]{0,32}")
MARKER = "ReRdp-managed"
EPHEMERAL = {"runtime", "run", "logs", ".lock", "game-window.json"}


class ProfileError(Exception):
    pass


def mounts_under(path):
    """Mount points at or below path, outermost first. os.path.ismount() misses bind mounts on one filesystem."""
    root = os.path.realpath(path)
    with open("/proc/self/mountinfo", encoding="utf-8", errors="surrogateescape") as stream:
        points = [re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split(" ")[4]) for line in stream]
    return [p for p in points if p == root or p.startswith(root.rstrip("/") + "/")]


def is_mount(path):
    return os.path.realpath(path) in mounts_under(path)


def _open_session_dir(home, parts, uid, gid, create=True):
    """Open home/parts... with O_NOFOLLOW on every component, creating missing
    directories owned by uid:gid. Returns a directory fd the caller must close.

    Any component that is a symlink or not a directory is refused, so even though
    this runs as root it never traverses a link planted in the account's home.
    """
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC

    def _open_dir(name, dir_fd):
        # Map 'missing / symlink / not a directory' to ProfileError; let unexpected
        # OSErrors (EACCES, EIO, ...) propagate rather than be mislabelled.
        try:
            return os.open(name, flags, dir_fd=dir_fd)
        except OSError as exc:
            if exc.errno in (errno.ENOENT, errno.ELOOP, errno.ENOTDIR):
                raise ProfileError(f"{name!r} is not a usable directory") from None
            raise

    try:
        dfd = os.open(home, flags)
    except OSError as exc:
        if exc.errno in (errno.ENOENT, errno.ELOOP, errno.ENOTDIR):
            raise ProfileError("the session home directory is not usable") from None
        raise
    try:
        for part in parts:
            if part in ("", ".", "..") or "/" in part:
                raise ProfileError("invalid session configuration path")
            try:
                nfd = os.open(part, flags, dir_fd=dfd)
            except FileNotFoundError:
                if not create:
                    raise ProfileError("the session profile configuration is missing") from None
                os.mkdir(part, 0o700, dir_fd=dfd)
                nfd = _open_dir(part, dfd)          # a raced swap -> ProfileError, not raw OSError
            except NotADirectoryError:
                raise ProfileError(f"{part!r} is not a plain folder") from None
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise ProfileError(f"{part!r} is a symlink; refusing") from None
                raise
            os.close(dfd)
            dfd = nfd
            # Ownership/mode are set only here, through the fd (opened O_NOFOLLOW, so it
            # can never be a symlink) -- no by-name chown that a race could redirect.
            os.fchown(dfd, uid, gid)
            os.fchmod(dfd, 0o700)
        return dfd
    except BaseException:
        os.close(dfd)
        raise


def _write_session_file(dfd, leaf, data, uid, gid, mode=0o600):
    """Atomically write `data` to `leaf` inside directory `dfd`, owned uid:gid.

    A random temp name opened O_EXCL|O_NOFOLLOW, then an atomic rename, so a
    symlink planted at `leaf` is replaced (never followed) and a planted temp file
    cannot cause a permanent failure.
    """
    if "/" in leaf or leaf in ("", ".", ".."):
        raise ProfileError("invalid session configuration file name")
    blob = data if isinstance(data, bytes) else data.encode()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    for _ in range(8):
        tmp = f".{leaf}.{secrets.token_hex(8)}.new"
        try:
            fd = os.open(tmp, flags, mode, dir_fd=dfd)
        except FileExistsError:
            continue
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(blob)
                handle.flush()
                os.fchown(handle.fileno(), uid, gid)
                os.fchmod(handle.fileno(), mode)
                os.fsync(handle.fileno())
            os.rename(tmp, leaf, src_dir_fd=dfd, dst_dir_fd=dfd)
            return
        except BaseException:
            try:
                os.unlink(tmp, dir_fd=dfd)
            except OSError:
                pass
            raise
    raise ProfileError("could not create a temporary file for the session setting")


RENDER_MODES = ("auto", "software", "hardware")
CLIENT_MODES = ("cordial", "sober")
FPS_PRESETS = ("default", "60", "90", "120", "144", "160", "165", "180", "200", "240", "360", "480")
FPS_MODES = FPS_PRESETS
FPS_CUSTOM_MIN = 1
FPS_CUSTOM_MAX = 1000


def valid_fps(value):
    value = str(value or "").strip()
    if value == "default":
        return True
    try:
        number = int(value)
    except (TypeError, ValueError):
        return False
    return FPS_CUSTOM_MIN <= number <= FPS_CUSTOM_MAX


def normalize_fps(value):
    value = str(value or "").strip()
    return value if valid_fps(value) else "default"


def client_mode(home):
    try:
        value = (Path(home) / ".config/rerdp/cordial-client").read_text().strip()
    except OSError:
        return "cordial"
    return value if value in CLIENT_MODES else "cordial"


def write_client_mode(home, uid, gid, value):
    if value not in CLIENT_MODES:
        raise ProfileError("invalid client choice")
    dfd = _open_session_dir(home, (".config", "rerdp"), uid, gid, create=True)
    try:
        _write_session_file(dfd, "cordial-client", value + "\n", uid, gid)
    finally:
        os.close(dfd)


def render_mode(home):
    try:
        value = (Path(home) / ".config/rerdp/cordial-render").read_text().strip()
    except OSError:
        return "auto"
    return value if value in RENDER_MODES else "auto"


def write_render_mode(home, uid, gid, value):
    if value not in RENDER_MODES:
        raise ProfileError("invalid Cordial rendering mode")
    dfd = _open_session_dir(home, (".config", "rerdp"), uid, gid, create=True)
    try:
        _write_session_file(dfd, "cordial-render", value + "\n", uid, gid)
    finally:
        os.close(dfd)


def fps_mode(home):
    try:
        value = (Path(home) / ".config/rerdp/cordial-fps").read_text().strip()
    except OSError:
        return "default"
    return normalize_fps(value)


def write_fps(home, uid, gid, value):
    value = str(value or "").strip()
    if not valid_fps(value):
        raise ProfileError("invalid Cordial FPS limit")
    if value != "default":
        value = str(int(value))
    dfd = _open_session_dir(home, (".config", "rerdp"), uid, gid, create=True)
    try:
        _write_session_file(dfd, "cordial-fps", value + "\n", uid, gid)
    finally:
        os.close(dfd)


def read_selection(home):
    try:
        name = (Path(home) / ".config/rerdp/cordial-profile").read_text().strip()
    except OSError:
        return None
    return name if NAME.fullmatch(name) else None


def write_selection(home, uid, gid, name):
    if not NAME.fullmatch(name or ""):
        raise ProfileError("invalid profile name")
    dfd = _open_session_dir(home, (".config", "rerdp"), uid, gid, create=True)
    try:
        _write_session_file(dfd, "cordial-profile", name + "\n", uid, gid)
    finally:
        os.close(dfd)


def provision_shortcuts(home, uid, gid):
    """Install the two launchers in an existing session home."""
    entries = {
        "rerdp-cordial.desktop": """[Desktop Entry]
Type=Application
Name=ReRDP Cordial
Comment=Launch the Cordial profile selected for this session
Exec=/usr/bin/rerdp cordial %u
Icon=applications-games
Terminal=false
Categories=Game;
MimeType=x-scheme-handler/roblox;x-scheme-handler/roblox-player;
""",
        "rerdp-revo.desktop": """[Desktop Entry]
Type=Application
Name=ReRDP Revolution Macro
Comment=Start Revo against the selected Cordial profile
Exec=/usr/bin/rerdp revo
Icon=applications-games
Terminal=false
Categories=Game;
""",
        "org.vinegarhq.Sober.desktop": """[Desktop Entry]
Type=Application
Name=Sober
NoDisplay=true
Hidden=true
""",
        "io.github.luohoa97.Cordial.desktop": """[Desktop Entry]
Type=Application
Name=Cordial
NoDisplay=true
Hidden=true
""",
        "com.revolutionmacro.RevolutionMacro.desktop": """[Desktop Entry]
Type=Application
Name=Revolution Macro
NoDisplay=true
Hidden=true
""",
    }
    try:
        from .cordial_compat import installed_revo_ids
        for app_id in installed_revo_ids():
            if app_id != "com.revolutionmacro.RevolutionMacro":
                entries[app_id + ".desktop"] = ("[Desktop Entry]\nType=Application\n"
                                                "Name=Revolution Macro\nNoDisplay=true\nHidden=true\n")
    except Exception:
        pass
    if paths.BIN != "/usr/bin/rerdp":
        entries = {name: body.replace("/usr/bin/rerdp", paths.BIN) for name, body in entries.items()}
    for parts in ((".local", "share", "applications"), ("Desktop",)):
        dfd = _open_session_dir(home, parts, uid, gid, create=True)
        try:
            # The nested-Wayland login launcher was removed; delete its old entry.
            try:
                os.unlink("rerdp-cordial-login.desktop", dir_fd=dfd)
            except OSError:
                pass
            in_desktop = parts[-1] == "Desktop"
            for name, body in entries.items():
                if in_desktop and name not in ("rerdp-cordial.desktop", "rerdp-revo.desktop"):
                    # Move a stock launcher aside once, keeping it as a dotfile backup.
                    try:
                        mode = os.lstat(name, dir_fd=dfd).st_mode
                    except OSError:
                        continue
                    if stat.S_ISREG(mode) or stat.S_ISLNK(mode):
                        try:
                            os.lstat("." + name, dir_fd=dfd)
                        except FileNotFoundError:
                            os.rename(name, "." + name, src_dir_fd=dfd, dst_dir_fd=dfd)
                    continue
                # Advisory skip of a user-made symlink; if one is raced in after this
                # check, _write_session_file's atomic rename replaces it, never follows it.
                try:
                    if stat.S_ISLNK(os.lstat(name, dir_fd=dfd).st_mode):
                        continue
                except OSError:
                    pass
                _write_session_file(dfd, name, body, uid, gid, mode=0o755)
        finally:
            os.close(dfd)


def process_identity(pid):
    try:
        fields = Path("/proc", str(pid), "stat").read_bytes().rsplit(b")", 1)[1].split()
        return None if fields[0] in (b"Z", b"X") else fields[19].decode()
    except (OSError, IndexError):
        return None


def identities(actor_uid, entries):
    """Return (owner, actor, session-name) only for a registry owner or managed account."""
    actor = pwd.getpwuid(actor_uid)
    mine = [e for e in entries if e.get("uid") == actor_uid and e.get("owner") is not None]
    owned = [e for e in entries if e.get("owner") == actor_uid]
    if mine:
        entry = mine[0]
        if actor.pw_gecos != MARKER or entry["owner"] == actor_uid:
            raise ProfileError("refusing: the session account does not match the registry")
        return pwd.getpwuid(entry["owner"]), actor, entry["name"]
    if owned:
        if actor.pw_gecos == MARKER:
            raise ProfileError("refusing: a managed account cannot own a profile library")
        return actor, actor, None
    raise ProfileError("no ReRDP sessions belong to this account")


class Library:
    def __init__(self, root, views, owner, actor, session_name, store=None, home_lookup=None):
        self.base = Path(store or Path(root) / str(owner.pw_uid))
        self.views = Path(views) / str(owner.pw_uid)
        self.owner, self.actor, self.session_name = owner, actor, session_name
        self.home_lookup = home_lookup
        self.catalog_path = self.base / "catalog.json"
        self.lock_path = self.base / ".lock"

    def _locked(self):
        try:
            self.base.mkdir(mode=0o700, parents=True, exist_ok=True)
            lock = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError as exc:
            raise ProfileError(f"could not open the Cordial profile storage: {exc}") from exc
        fcntl.flock(lock, fcntl.LOCK_EX)
        return lock

    def _catalog(self):
        try:
            data = json.loads(self.catalog_path.read_text())
        except FileNotFoundError:
            return {"version": 1, "profiles": {}}
        except (OSError, ValueError) as e:
            raise ProfileError(f"could not read the Cordial profile catalog: {e}") from e
        if not isinstance(data, dict) or not isinstance(data.get("profiles"), dict):
            raise ProfileError("the Cordial profile catalog has an invalid format")
        return data

    def _save(self, data):
        tmp = self.catalog_path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.catalog_path)
        except OSError as exc:
            raise ProfileError(f"could not save the Cordial profile catalog: {exc}") from exc

    def profile_path(self, name):
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise ProfileError("use 1-64 letters, digits, - or _ for the profile name")
        return self.base / "profiles" / name

    def _check_label(self, username):
        if username and (not isinstance(username, str) or not LABEL.fullmatch(username)):
            raise ProfileError("the Roblox username has unsupported characters or is too long")

    def create(self, name, username=""):
        path = self.profile_path(name)
        self._check_label(username)
        lock = self._locked()
        try:
            data = self._catalog()
            if path.exists() or name in data["profiles"]:
                raise ProfileError("that Cordial profile already exists")
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.mkdir(mode=0o700)
            data["profiles"][name] = {"username": username, "imported": False}
            self._save(data)
            return self._row(name, data)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            os.close(lock)

    def label(self, name, username):
        self.profile_path(name)
        self._check_label(username)
        lock = self._locked()
        try:
            data = self._catalog()
            if name not in data["profiles"] or not self.profile_path(name).is_dir():
                raise ProfileError("no such Cordial profile")
            data["profiles"][name]["username"] = username
            self._save(data)
            return self._row(name, data)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            os.close(lock)

    def delete(self, name):
        path = self.profile_path(name)
        lock = self._locked()
        try:
            data = self._catalog()
            if name not in data["profiles"] or not path.is_dir():
                raise ProfileError("no such Cordial profile")
            if self._row(name, data)["busy"]:
                raise ProfileError("that Cordial profile is in use by a running session")
            shutil.rmtree(path)
            del data["profiles"][name]
            self._save(data)
            return {"deleted": name}
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            os.close(lock)

    def _row(self, name, data):
        meta = data["profiles"][name]
        username = meta.get("username", "")
        claim = meta.get("claim")
        live = bool(claim and self._claim_live(claim))
        return {"name": name, "username": username,
                "title": f"{name} - {username}" if username else name,
                "busy": live, "busy_session": claim.get("session") if live else None}

    def catalog(self):
        lock = self._locked()
        try:
            data = self._catalog()
            rows = [self._row(n, data) for n in sorted(data["profiles"])
                    if self.profile_path(n).is_dir()]
            return {"owner": self.owner.pw_name, "profiles": rows}
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            os.close(lock)

    @staticmethod
    def _account_lock_held(target):
        """True only while a Cordial in that account holds its own profile lock."""
        path = Path(target) / ".lock"
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            return False
        if not stat.S_ISREG(info.st_mode):
            raise ProfileError("the profile lock was replaced")
        try:
            fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise ProfileError(f"could not check the Cordial profile lock: {exc}") from exc
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
            return False
        finally:
            os.close(fd)

    def _settle_stale(self, name, claim):
        """Unmount a dead claim's account view when no Cordial still holds it."""
        try:
            old = int(claim["uid"])
        except (KeyError, TypeError, ValueError):
            return
        try:
            target = self._target(name, old, create=False)
        except (ProfileError, KeyError):         # KeyError: that session account was deleted
            return
        if not is_mount(target):
            return
        if self._account_lock_held(target):
            raise ProfileError("Cordial is still running for the previous claim")
        # Unmounting can uncover account-local data; never delete the target.
        try:
            self.unmount(target)
            if os.path.isdir(target) and os.listdir(target):
                self._quarantine_view(name, old)
        except OSError as exc:
            raise ProfileError(f"could not release the old Cordial profile folder: {exc}") from exc

    def _quarantine_view(self, name, uid):
        """Set a non-empty unmounted view aside, preserving its data.

        A stale view from an older claim blocks every future claim with
        "refusing to replace it". Renaming keeps the data recoverable without
        deleting anything; the fresh view is created for the new mount.
        """
        current = self._target(name, uid, create=False)
        if is_mount(current):
            raise ProfileError("that profile folder is already mounted")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        aside = current.with_name(f"{current.name}.local-{stamp}")
        suffix = 1
        while os.path.lexists(aside):
            suffix += 1
            aside = current.with_name(f"{current.name}.local-{stamp}-{suffix}")
        os.rename(current, aside)
        os.lchown(aside, uid, uid)
        os.mkdir(current, 0o700)
        os.lchown(current, uid, uid)
        return current

    def _claim_live(self, claim):
        pid = claim.get("supervisor")
        identity = claim.get("identity")
        if not isinstance(pid, int) or not isinstance(identity, str) or not identity:
            return False
        # Older catalogs included the scheduler state, which changes while alive.
        if process_identity(pid) != identity.split(":", 1)[0]:
            return False
        try:
            return Path("/proc", str(pid)).stat().st_uid == claim.get("uid")
        except OSError:
            return False

    def normalize(self, path, uid, gid):
        path = Path(path)
        expected = self.profile_path(path.name)
        if path != expected or path.is_symlink() or not path.is_dir():
            raise ProfileError("the profile folder was replaced")
        try:
            before = path.stat()
        except OSError as exc:
            raise ProfileError(f"could not read the profile folder: {exc}") from exc
        for parent, dirs, files in os.walk(path, followlinks=False, topdown=True):
            top = Path(parent) == path
            if top:
                dirs[:] = [d for d in dirs if d not in EPHEMERAL]
                files = [f for f in files if f not in EPHEMERAL]
            for entry in dirs + files:
                full = os.path.join(parent, entry)
                try:
                    info = os.lstat(full)
                    kind = info.st_mode & 0o170000
                    # Real Cordial profiles contain symlinks and hard links. Leave
                    # them alone: never follow, delete, or chown through them. The
                    # walk does not descend into symlinked directories.
                    if kind not in (0o040000, 0o100000) or info.st_nlink > 1:
                        continue
                    os.lchown(full, uid, gid)
                    os.chmod(full, 0o700 if kind == 0o040000 else 0o600, follow_symlinks=False)
                except FileNotFoundError:
                    # Cordial may still be finishing shutdown when reopening quickly.
                    continue
                except OSError as exc:
                    raise ProfileError(f"could not prepare the Cordial profile folder: {exc}") from exc
        try:
            after = path.stat()
            if (after.st_dev, after.st_ino) != (before.st_dev, before.st_ino) or path.is_symlink():
                raise ProfileError("the profile folder changed")
            os.lchown(path, uid, gid)
            os.chmod(path, 0o700, follow_symlinks=False)
        except FileNotFoundError:
            raise ProfileError("the profile folder was removed") from None
        except OSError as exc:
            raise ProfileError(f"could not prepare the Cordial profile folder: {exc}") from exc

    def _target(self, name, uid, create):
        home = Path(self.home_lookup(uid) if self.home_lookup else
                    (self.actor.pw_dir if uid == self.actor.pw_uid else pwd.getpwuid(uid).pw_dir))
        current = home
        try:
            info = os.lstat(home)
        except OSError as exc:
            raise ProfileError(f"the session home directory is not usable: {exc}") from exc
        if not stat.S_ISDIR(info.st_mode):
            raise ProfileError("the session home directory is not usable")
        for part in (".var", "app", "io.github.luohoa97.Cordial", "data", "cordial", "profiles", name):
            current = current / part
            try:
                info = os.lstat(current)
            except FileNotFoundError:
                if not create:
                    raise ProfileError("the account profile folder is missing") from None
                try:
                    os.mkdir(current, 0o700)
                    os.lchown(current, uid, uid)
                except OSError as exc:
                    raise ProfileError(f"could not create the profile folder: {exc}") from exc
                continue
            except OSError as exc:
                raise ProfileError(f"could not inspect the profile folder: {exc}") from exc
            if not stat.S_ISDIR(info.st_mode):
                raise ProfileError(f"{current} is not a plain folder")
            if create:
                try:
                    os.lchown(current, uid, uid)
                    os.chmod(current, 0o700, follow_symlinks=False)
                except OSError as exc:
                    raise ProfileError(f"could not prepare the profile folder: {exc}") from exc
        return current

    def target(self, name, uid):
        current = self._target(name, uid, create=True)
        if is_mount(current):
            raise ProfileError("that profile folder is already mounted")
        if any(current.iterdir()):
            raise ProfileError("that account already has a Cordial profile with this name; "
                               "refusing to replace it")
        return current

    def claim(self, name, supervisor):
        path = self.profile_path(name)
        identity = process_identity(supervisor)
        if not path.is_dir():
            raise ProfileError("no such Cordial profile")
        if not identity:
            raise ProfileError("the launching session is not running")
        try:
            if Path("/proc", str(supervisor)).stat().st_uid != self.actor.pw_uid:
                raise ProfileError("the launching process belongs to another account")
        except OSError:
            raise ProfileError("the launching process is not running")
        lock = self._locked()
        try:
            data = self._catalog()
            meta = data["profiles"].get(name)
            if meta is None:
                raise ProfileError("no such Cordial profile")
            previous = meta.get("claim") or {}
            if self._claim_live(previous):
                raise ProfileError(f"that profile is already in use by {previous['session']}")
            if previous:
                self._settle_stale(name, previous)
            # Older versions could leave this account's folder mounted after another session took over the claim.
            self._settle_stale(name, {"uid": self.actor.pw_uid})
            try:
                target = self.target(name, self.actor.pw_uid)
            except ProfileError as e:
                if "refusing to replace" not in str(e):
                    raise
                target = self._quarantine_view(name, self.actor.pw_uid)
            self.normalize(path, self.actor.pw_uid, self.actor.pw_gid)
            token = secrets.token_hex(16)
            meta["claim"] = {"token": token, "supervisor": supervisor, "identity": identity,
                             "uid": self.actor.pw_uid, "target": str(target),
                             "session": self.session_name or self.actor.pw_name}
            data["profiles"][name] = meta
            self._save(data)
            try:
                self.mount(path, target)
            except BaseException:
                meta.pop("claim", None)
                self._save(data)
                raise
            return {"profile": name, "token": token, "target": str(target)}
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            os.close(lock)

    def release(self, name, token):
        path = self.profile_path(name)
        lock = self._locked()
        try:
            data = self._catalog()
            meta = data["profiles"].get(name) or {}
            claim = meta.get("claim") or {}
            if not token or claim.get("token") != token:
                raise ProfileError("not the owner of this profile claim")
            target = self._target(name, int(claim["uid"]), create=False)
            if not is_mount(target):
                raise ProfileError("the account profile folder is no longer mounted")
            if self._account_lock_held(target):
                raise ProfileError("Cordial is still running for this profile")
            # Unmounting can uncover account-local data; never delete the target.
            self.unmount(target)
            for entry in EPHEMERAL:
                stale = path / entry
                if stale.is_dir() and not stale.is_symlink():
                    shutil.rmtree(stale, ignore_errors=True)
                else:
                    try:
                        stale.unlink()
                    except OSError:
                        pass
            self.normalize(path, 0, 0)
            meta.pop("claim", None)
            self._save(data)
            return {"released": True}
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            os.close(lock)

    def import_data(self, name, source, username=""):
        """Copy one existing profile's data once; the source is never modified."""
        self.profile_path(name)
        self._check_label(username)
        source = Path(source)
        if source.is_symlink() or not source.is_dir():
            raise ProfileError("the source profile is not a plain folder")
        lock = self._locked()
        try:
            data = self._catalog()
            if name in data["profiles"]:
                return None
            dest = self.profile_path(name)
            staged = dest.with_name(name + ".import")
            shutil.rmtree(staged, ignore_errors=True)
            staged.mkdir(mode=0o700, parents=True)
            (staged / "data").mkdir(mode=0o700)
            self._copy(source, staged / "data")
            os.replace(staged, dest)
            data["profiles"][name] = {"username": username, "imported": True}
            self._save(data)
            return self._row(name, data)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            os.close(lock)

    @staticmethod
    def _copy(source, dest):
        with os.scandir(source) as entries:
            for entry in entries:
                target = dest / entry.name
                if entry.is_symlink() or not (entry.is_dir(follow_symlinks=False)
                                              or entry.is_file(follow_symlinks=False)):
                    raise ProfileError("the source profile contains links or special files")
                if entry.is_dir(follow_symlinks=False):
                    target.mkdir(mode=0o700)
                    Library._copy(entry.path, target)
                else:
                    shutil.copyfile(entry.path, target)
                    os.chmod(target, 0o600)
        os.chmod(dest, 0o700)

    def import_flatpak(self, source_root):
        source_root = Path(source_root)
        if source_root.is_symlink() or not source_root.is_dir():
            raise ProfileError("the Cordial profile folder was not found")
        imported = []
        for entry in sorted(os.scandir(source_root), key=lambda e: e.name):
            if entry.name.startswith(".") or not entry.is_dir(follow_symlinks=False) or entry.is_symlink():
                continue
            data = Path(entry.path) / "data"
            if not data.is_dir() or data.is_symlink():
                continue
            try:
                row = self.import_data(entry.name, data)
            except ProfileError:
                shutil.rmtree(self.profile_path(entry.name).with_name(entry.name + ".import"),
                              ignore_errors=True)
                continue
            if row:
                imported.append(row["name"])
        return imported

    def mount(self, source, view):
        subprocess.run(["mount", "--bind", str(source), str(view)], check=True, timeout=30)

    def unmount(self, view):
        subprocess.run(["umount", str(view)], check=True, timeout=30)
