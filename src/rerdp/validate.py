"""Input validation. Everything that reaches a command line, a path or a file is checked here.

Uses re.fullmatch on purpose: "$" would accept a trailing newline.
"""
import re


class ValidationError(ValueError):
    pass


_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9 ._-]{0,30}[A-Za-z0-9._-])?")
_USER = re.compile(r"[a-z][a-z0-9_-]{1,30}")
_GEOM = re.compile(r"([0-9]{3,4})x([0-9]{3,4})")
DESKTOPS = ("mate", "xfce", "cinnamon", "lxqt")
RESERVED = frozenset("""root daemon bin sys sync games man lp mail news uucp proxy nobody backup list irc
www-data sshd gdm sddm lightdm polkitd messagebus dbus rpc rpcuser postgres mysql admin wheel sudo users
operator systemd-network systemd-resolve systemd-oom systemd-coredump chrony avahi colord geoclue
pipewire rtkit flatpak nm-openvpn tss unbound""".split())


def session_name(v):
    if not isinstance(v, str) or not _NAME.fullmatch(v):
        raise ValidationError("session name: 1-32 characters, letters, digits, space, . _ -")
    return v


def username(v):
    if not isinstance(v, str) or not _USER.fullmatch(v):
        raise ValidationError("username: 2-31 characters, lowercase letters, digits, _ -, starting with a letter")
    if v in RESERVED:
        raise ValidationError(f"username '{v}' is reserved")
    return v


def geometry(v):
    m = _GEOM.fullmatch(v) if isinstance(v, str) else None
    if not m or not (640 <= int(m.group(1)) <= 7680 and 480 <= int(m.group(2)) <= 4320):
        raise ValidationError("geometry must look like 1366x768 (640-7680 x 480-4320)")
    return v


def desktop(v):
    if v not in DESKTOPS:
        raise ValidationError("desktop must be one of: " + ", ".join(DESKTOPS))
    return v


_NODE = re.compile(r"/dev/dri/renderD[0-9]{1,3}")


def gpu(v):
    """auto = let Xvnc pick a GPU (default), off = software rendering, or one render node."""
    if v in ("off", "auto") or (isinstance(v, str) and _NODE.fullmatch(v)):
        return v
    raise ValidationError("gpu must be off, auto or a /dev/dri/renderD* node")


def password(v, allow_short=False):
    lo = 1 if allow_short else 8
    if not isinstance(v, str) or not (lo <= len(v) <= 128) or any(c in v for c in "\n\r\0"):
        raise ValidationError(f"password: {lo}-128 characters, no line breaks")
    return v
