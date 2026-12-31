"""Dependencies that an in-app update cannot install by itself.

The list lives in data/update-requirements.txt so a release can add one without
touching code. Lines: "lib:<soname>" or "cmd:<program>";
"#" starts a comment.
"""
import ctypes
import os
import shutil

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "update-requirements.txt")


def declared():
    """[(kind, name)] from the requirements file, ignoring comments and blanks."""
    out = []
    try:
        with open(PATH, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return out
    for line in lines:
        line = line.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        kind, name = line.split(":", 1)
        if kind in ("lib", "cmd") and name.strip():
            out.append((kind, name.strip()))
    return out


def missing():
    """Names from the requirements file that this computer cannot satisfy."""
    gone = []
    for kind, name in declared():
        if kind == "cmd":
            if not shutil.which(name):
                gone.append(name)
        else:
            try:
                ctypes.CDLL(name)
            except OSError:
                gone.append(name)
    return gone
