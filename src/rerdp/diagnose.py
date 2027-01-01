"""Known-problem checks for a session, shared by the helper and the GUI."""
import os
import re
import time

LOG_DIR = "/var/log/rerdp"
_FPS_RE = re.compile(r"median_fps\s*[:=]\s*(\d+)")
_RATE_RE = re.compile(r"\(([0-9.]+)/s\)")

# Substrings that have shown up in real session logs. Kept as plain markers so a
# future release can add one without touching the analysis flow.
MARKERS = {
    "no_build": "there is no Roblox build to run",
    "links": "profiles may not contain links or special files",
    "refusing": "refusing to replace it",
    "amd_crash": "SIGSEGV",
    "amd_crash2": "handshake failed",
    "dri3": "No DRI3 support detected",
    "webview": "there is no Wayland host window",
    "refused_grab": "X11 pointer lock was refused",
    "egl_fail": "failed to create dri2 screen",
    "nvidia_null": "failed to load driver: nvidia-drm",
    "dri_perm": "failed to open /dev/dri/card",
    "dri3_fail": "DRI3 error: Could not get DRI3 device",
    "gbm_missing": "Built without GBM support",
    "cordial_software": "retrying once with software Vulkan",
}


def cordial_fps(user):
    """Return the latest Cordial median FPS read from this session's log, or None."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", str(user or "")):
        return None
    path = os.path.join(LOG_DIR, user, "cordial.log")
    for candidate in (path, path + ".1"):
        try:
            if time.time() - os.path.getmtime(candidate) > 180:
                continue
            with open(candidate, "rb") as stream:
                stream.seek(max(0, os.path.getsize(candidate) - 200_000))
                text = stream.read().decode(errors="replace")
        except OSError:
            continue
        matches = _FPS_RE.findall(text)
        if matches:
            return int(matches[-1])
        rates = _RATE_RE.findall(text)
        if rates:
            try:
                return int(round(float(rates[-1])))
            except ValueError:
                return None
    return None


def log_flags(text):
    return {name: marker in text for name, marker in MARKERS.items()}


def analyze(facts):
    """Return [{"severity","title","detail","fix"}] for known problems.

    `facts` keys: client, running, profile, cordial_installed, revo_installed,
    sober_installed, build, sober_apk (bool), logs (dict from log_flags).
    """
    issues = []

    def add(severity, title, detail, fix):
        issues.append({"severity": severity, "title": title, "detail": detail, "fix": fix})

    if not facts.get("running"):
        add("info", "Session is stopped",
            "Cordial and Revo only run while the session desktop is running.",
            "Press Start on this session, then open ReRDP Cordial or Revo inside it.")

    logs = facts.get("logs") or {}
    software = facts.get("graphics") == "software"
    if software or logs.get("egl_fail") or logs.get("nvidia_null"):
        if facts.get("client") == "sober" or software:
            add("warning", "3D apps may run at very low FPS",
                "This session is set to Software graphics"
                + (" and the log shows Mesa EGL/DRI3 failed to create a hardware screen." if logs.get("egl_fail") else ".")
                + " Sober and other games can fall back to software rendering.",
                "Session settings -> Session graphics: set Graphics to Automatic or a real GPU, "
                "set Games use to Recommended, then restart the session.")
    if facts.get("gpu_groups_ok") is False or logs.get("dri_perm"):
        add("warning", "Session account cannot open GPU devices",
            "The session log shows /dev/dri/card permission denied or the account is missing "
            "the video or render group. Xvnc can fall back to software or crash when a game starts.",
            "Update ReRDP to the latest version, then stop and start the session so it can add "
            "the video and render groups.")
    if not software and (logs.get("gbm_missing") or logs.get("dri3_fail")):
        add("warning", "Hardware GPU rendering is unavailable",
            "Xvnc could not initialize DRI3"
            + (" because the bundled TigerVNC was built without GBM support." if logs.get("gbm_missing")
               else ".")
            + " Games may still render on the GPU, but the session desktop uses software presentation.",
            "Reinstall the latest ReRDP / TigerVNC payload, or set Graphics to Software if you need stability.")
    if facts.get("mixed_gpus"):
        add("info", "Mixed NVIDIA and other GPU detected",
            "ReRDP keeps Xvnc and 3D apps on the same GPU to avoid cross-GPU DRI3 crashes. "
            "NVIDIA's driver is slower with Xvnc, especially on older GTX cards. If FPS is low, "
            "set Session settings -> Session graphics to the AMD or Intel render node and restart.",
            "Leave Graphics on Automatic, or try the other GPU listed under Session graphics if NVIDIA FPS is low.")

    if facts.get("client") == "sober":
        if not facts.get("sober_installed"):
            add("error", "Sober is not installed",
                "This session is set to use Sober, but the Flatpak is missing.",
                "Install Sober from Flathub, or set the client back to Cordial.")
        return issues

    if facts.get("client") != "sober" and not facts.get("cordial_installed"):
        add("error", "Cordial is not installed",
            "This session is set to Cordial, but the Flatpak is missing.",
            "Install it with: flatpak install --system cordial io.github.luohoa97.Cordial")

    if not facts.get("revo_installed"):
        add("info", "Revolution Macro is not installed",
            "The ReRDP Revolution Macro launcher cannot start without it.",
            "Install Revolution Macro from Flathub, or ignore this if you do not use macros.")

    if logs.get("cordial_software"):
        add("warning", "Cordial is using software rendering (low FPS)",
            "Cordial crashed at startup and ReRDP relaunched it with Mesa software Vulkan, "
            "which is much slower than the GPU.",
            "Update your GPU driver, restart the session, and check Settings -> Drivers & graphics. "
            "On AMD, set Cordial rendering to Auto or Hardware only.")
    if facts.get("cordial_installed") and facts.get("client") != "sober" and not facts.get("profile"):
        add("error", "No Cordial profile selected",
            "Cordial and Revo need a profile before they can start.",
            "Session settings -> Roblox -> Change, then choose or create a profile.")

    if facts.get("cordial_installed") and facts.get("client") != "sober" \
            and not facts.get("build") and not facts.get("sober_apk"):
        if facts.get("owner_build"):
            add("error", "No Roblox build in this session",
                "Your desktop Cordial has a build, but each session keeps its own.",
                "Open ReRDP Cordial in this session once and press Download, or import an APK there.")
        else:
            add("error", "No Roblox build for Cordial",
                "Cordial has nothing to run and ReRDP found no Sober APK to reuse.",
                "Open ReRDP Cordial once and use Quick Sign-In; let it download or import "
                "a Roblox build. Sober's downloaded build is reused automatically next time.")

    if logs.get("amd_crash") and logs.get("dri3"):
        add("warning", "Cordial crashed while starting (AMD + no DRI3)",
            "The session has no DRI3 and the AMD driver crashed during presentation.",
            "Set Settings -> Drivers & graphics -> AMD -> Cordial rendering to Auto or Software.")
    if logs.get("links"):
        add("warning", "A Cordial profile contains links",
            "An older ReRDP refused profiles with symlinks or hard links.",
            "Update ReRDP to 1.0.48 or newer; those entries are now left alone.")
    if logs.get("refusing"):
        add("warning", "A stale profile view blocked a launch",
            "A previous session left a non-empty profile folder behind.",
            "Update ReRDP to 1.0.50 or newer; it moves the old folder aside automatically.")
    if logs.get("no_build") and (facts.get("build") or facts.get("sober_apk")):
        add("info", "An earlier launch had no Roblox build",
            "The log records a launch before a build was available.",
            "Start ReRDP Cordial again; the build is present now.")
    if logs.get("webview"):
        add("info", "Sign-in page cannot be drawn on X11",
            "Cordial's web views need Wayland, which this X11 session does not have.",
            "Use Quick Sign-In, which works on X11, or switch this session to Sober.")

    return issues


REVO_NOISE = ('portmaster', '"event"', 'Executing routine', 'Finished execution',
              'computeSessionTotal', 'Report data', '[hotkey]', 'failed to init GTK',
              'Crash supervisor', 'Revo mask profile', 'Sanitized call trace', 'Looking for matches')
REVO_WORDS = ('Macro', 'Roblox', 'Gather', 'Sentry', 'Sprinkler', 'Vic Hop',
              'Stream', 'presence', 'ERROR', 'WARNING', 'session')


def recent_revo(text, limit=6):
    """Last meaningful Revo log lines, without JSON telemetry or portmaster noise."""
    found = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith('[') or ']' not in line:
            continue
        if any(word in line for word in REVO_NOISE):
            continue
        stamp, rest = line[1:].split(']', 1)
        rest = rest.strip()
        if not rest:
            continue
        if not any(word in rest for word in REVO_WORDS):
            continue
        found.append({"time": stamp, "message": rest[:300]})
    return found[-limit:]


def activity(text):
    """Last Revo line that is not debug or telemetry noise."""
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("[") or "]" not in line:
            continue
        if any(word in line for word in REVO_NOISE):
            continue
        stamp, rest = line[1:].split("]", 1)
        rest = rest.strip()
        if not rest or "DEBUG" in rest[:12]:
            continue
        return f"{stamp}  {rest[:110]}"
    return ""


def current(user):
    """What Revo is doing now, read straight from the session's log.

    The log carries a read ACL for the account that started the session, so the
    GUI reads it without going through the root helper.
    """
    path = os.path.join(LOG_DIR, user, "revo.log")
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 120_000))
            text = f.read().decode(errors="replace")
    except OSError:
        return ""
    return activity(text)
