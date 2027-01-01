"""Check GitHub for a newer ReRDP release."""
import json
import re
import urllib.request

REPO = "mikikraw/ReRDP"
API = "https://api.github.com/repos/{repo}/releases/latest"
TIMEOUT = 6


def version(value):
    """Numbers from a tag, so v1.0.70 compares as [1, 0, 70]."""
    return [int(n) for n in re.findall(r"\d+", value or "")[:3]]


def newer(tag, current):
    return version(tag) > version(current)


def latest(repo=REPO):
    """(tag, page url) of the newest published release, or (None, None)."""
    request = urllib.request.Request(API.format(repo=repo), headers={"User-Agent": "ReRDP"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            data = json.load(response)
    except (OSError, ValueError):
        return None, None
    tag = data.get("tag_name") or ""
    if not version(tag):
        return None, None
    return tag.lstrip("vV"), data.get("html_url") or ""
