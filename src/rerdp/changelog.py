"""Editable release notes and per-user acknowledgment, independent of GTK."""
from pathlib import Path

from . import __version__, settings

PATH = Path(__file__).with_name("data") / "CHANGELOG.txt"


def pending():
    if settings.load()["changelog_seen"] == __version__:
        return ""
    try:
        return PATH.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def acknowledge():
    state = settings.load()
    state["changelog_seen"] = __version__
    settings.save(state)
