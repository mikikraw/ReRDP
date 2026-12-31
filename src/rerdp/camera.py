"""Optional patched TigerVNC that keeps the game camera turning past the window edge.

The camera fix lives in two patched programs, Xvnc and vncviewer, shipped under
data/camera/<distro>/. They are used only when they actually run here; otherwise ReRDP
keeps the system TigerVNC and behaves exactly as before.
"""
import os
import subprocess

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "camera")
# Installer choice: "patched" (default) or "official". System-wide, survives updates.
POLICY = "/etc/rerdp/tigervnc"
TIMEOUT = 10
_cache = None


def _os_release():
    values = {}
    try:
        with open("/etc/os-release", encoding="utf-8", errors="replace") as f:
            for line in f:
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip().strip('"')
    except OSError:
        pass
    return values


def release():
    """(ID, VERSION_ID) from /etc/os-release, empty when the file is missing."""
    values = _os_release()
    return values.get("ID", ""), values.get("VERSION_ID", "")


def family():
    """ID_LIKE bases, so derivatives such as CachyOS can use the arch build."""
    return _os_release().get("ID_LIKE", "").split()


def preference():
    """'patched' unless the installer recorded 'official'."""
    try:
        with open(POLICY, encoding="utf-8") as f:
            return "official" if f.read().strip() == "official" else "patched"
    except OSError:
        return "patched"


def candidates():
    """Payload folders for this host, most specific first: exact, then ID_LIKE."""
    distro, version = release()
    seen = []
    for base in [distro, *family()]:
        for name in (f"{base}-{version}", base):
            if name and not name.startswith("-") and name not in seen:
                seen.append(name)
                yield os.path.join(DATA, name)


def _runs(path, marker):
    """True when the program starts and prints its expected help marker."""
    if not (os.path.isfile(path) and os.access(path, os.X_OK)):
        return False
    try:
        p = subprocess.run([path, "-help"], capture_output=True, text=True, timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return False
    return marker in (p.stdout + p.stderr)


def decided():
    """True once the installer or Settings recorded a choice."""
    return os.path.exists(POLICY)


def integrity():
    """What the Settings 'check' button reports: does each bundled program run here."""
    info = {"choice": preference(), "folder": None, "xvnc": False, "viewer": False, "size": 0}
    for folder in candidates():
        if not os.path.isdir(folder):
            continue
        xvnc, viewer = os.path.join(folder, "Xvnc"), os.path.join(folder, "vncviewer")
        # Report each program separately: one broken binary is the useful detail.
        info["xvnc"] = _runs(xvnc, "RelativePointer")
        info["viewer"] = _runs(viewer, "TigerVNC")
        info["folder"] = os.path.basename(folder)
        info["size"] = sum(os.path.getsize(p) for p in (xvnc, viewer) if os.path.exists(p))
        if info["xvnc"] and info["viewer"]:
            break
    return info


def _probe():
    if preference() == "official":
        return {"active": False, "xvnc": None, "viewer": None,
                "reason": "official TigerVNC chosen at install"}
    for folder in candidates():
        xvnc, viewer = os.path.join(folder, "Xvnc"), os.path.join(folder, "vncviewer")
        # Xvnc lists the camera option; the viewer only prints its banner, so a
        # working banner plus the shipped pair is as far as a probe can go.
        if _runs(xvnc, "RelativePointer") and _runs(viewer, "TigerVNC"):
            return {"active": True, "xvnc": xvnc, "viewer": viewer,
                    "reason": "patched TigerVNC from " + os.path.basename(folder)}
    return {"active": False, "xvnc": None, "viewer": None,
            "reason": "no bundled TigerVNC build matches this system"}


def status():
    """Cached {'active', 'xvnc', 'viewer', 'reason'} for the current host."""
    global _cache
    if _cache is None:
        _cache = _probe()
    return dict(_cache)
