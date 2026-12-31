"""Keep ReRDP session accounts off the login screen.

GDM and LightDM list the users that AccountsService reports. AccountsService reads one small file per account,
/var/lib/AccountsService/users/<name>; `SystemAccount=true` in its [User] section removes the account from the
login list. Nothing else changes: the account, its password and the login manager's own configuration are untouched.
Runs as root (helper, installer). Does nothing where AccountsService is not installed.
"""
import os

from . import validate as V

DIR = "/var/lib/AccountsService/users"


def with_system_account(text):
    """Return `text` (an AccountsService user file) with SystemAccount=true in [User]; other keys are kept."""
    lines = text.splitlines()
    start = next((i for i, l in enumerate(lines) if l.strip() == "[User]"), None)
    if start is None:
        return "\n".join(["[User]", "SystemAccount=true", *lines]) + "\n"
    end = next((i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
    for i in range(start + 1, end):
        if lines[i].split("=", 1)[0].strip() == "SystemAccount":
            lines[i] = "SystemAccount=true"
            break
    else:
        lines.insert(start + 1, "SystemAccount=true")
    return "\n".join(lines) + "\n"


def hide(user, directory=DIR):
    """Hide the account from the login screen. Idempotent. Returns False when AccountsService is not present."""
    V.username(user)
    if not os.path.isdir(directory):
        return False
    path = os.path.join(directory, user)
    try:
        with open(path) as f:
            old = f.read()
    except FileNotFoundError:
        old = ""
    new = with_system_account(old)
    if new != old:
        tmp = path + ".rerdp-new"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(new)
        os.replace(tmp, path)
    return True


def unhide(user, directory=DIR):
    """Remove the account's AccountsService file (userdel leaves it behind)."""
    V.username(user)
    try:
        os.unlink(os.path.join(directory, user))
    except OSError:
        pass
