"""Planning logic for the GTK installer. No GTK imports so it is easy to test."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import tui as backend  # noqa: E402

VERSION = backend.VERSION
ROOT = backend.ROOT
PREVIEW_DESKTOPS = {
    "cinnamon": ("Cinnamon", "cinnamon-session", {
        "dnf": ["cinnamon-session", "muffin", "cinnamon", "cinnamon-desktop", "gnome-terminal"],
        "pacman": ["cinnamon", "muffin", "cinnamon-session", "cinnamon-desktop", "gnome-terminal"],
        "apt": ["cinnamon-core"]}),
    "lxqt": ("LXQt", "lxqt-session", {
        "dnf": ["lxqt-session", "openbox", "lxqt-panel", "lxqt-runner", "qterminal"],
        "pacman": ["lxqt-session", "openbox", "lxqt-panel", "lxqt-runner", "qterminal"],
        "apt": ["lxqt-core"]}),
}


def desktop_info(key, preview=False):
    if key in backend.DESKTOPS:
        return backend.DESKTOPS[key]
    return PREVIEW_DESKTOPS.get(key) if preview else None


def inspect_system():
    rel = backend.os_release()
    pm = backend.package_manager()
    atomic = backend.atomic_system(rel)
    missing = []
    for name, check, pk in backend.CHECKS:
        try:
            ok = bool(check())
        except Exception:
            ok = False
        if not ok:
            missing.append({
                "name": name,
                "packages": backend.packages_for(name, pm, pk.get(pm, []), rel) if pm else [],
            })
    installed = {key: all(map(backend.have, value[1])) for key, value in backend.DESKTOPS.items()}
    return {
        "release": rel,
        "pm": pm,
        "atomic": atomic,
        "missing": missing,
        "installed_desktops": installed,
        "current": backend.installer.current_version(),
        "version": VERSION,
    }


def build_plan(action, desktops, patched, state=None, preview=False):
    state = state or inspect_system()
    desktops = [d for d in desktops if desktop_info(d, preview) is not None]
    plan = {
        "action": action,
        "desktops": desktops,
        "desktop_labels": [desktop_info(d, preview)[0] for d in desktops],
        "preview": bool(preview),
        "patched": bool(patched),
        "state": state,
        "commands": [],
        "steps": [],
        "blocks": [],
        "errors": [],
    }
    if action == "uninstall":
        plan["steps"] = [("uninstall", "Removing ReRDP application files")]
        return plan
    pm = state["pm"]
    atomic = state["atomic"]
    if pm is None:
        plan["errors"].append("No supported package manager found (dnf, pacman or apt).")
    required = sorted({pkg for item in state["missing"] for pkg in item["packages"]})
    blocks = []
    if required:
        blocks.append({"label": "Required components", "packages": required})
    for desktop in desktops:
        if not state["installed_desktops"].get(desktop):
            info = desktop_info(desktop, preview)
            blocks.append({
                "label": info[0] + " desktop",
                "packages": list(info[2].get(pm, [])),
            })
    plan["blocks"] = blocks
    if blocks and pm:
        apt = backend.package_manager_command(pm)
        if pm == "apt":
            plan["steps"].append(("pkg", [apt or "apt-get", "update"], "Updating package lists"))
        for block in blocks:
            if not block["packages"]:
                continue
            command = backend.install_cmd(pm, block["packages"], atomic=atomic)
            plan["steps"].append(("pkg", command, "Installing " + block["label"]))
    plan["steps"].append(("files", "Installing ReRDP " + VERSION + " application files"))
    return plan


def summary_rows(plan):
    action = plan["action"]
    if action == "uninstall":
        return [
            ("Uninstall ReRDP", "Application files will be removed from /usr/lib/rerdp."),
            ("Kept", "Sessions, accounts, settings and /var/lib/rerdp are not touched."),
        ]
    state = plan.get("state") or {}
    current = state.get("current")
    if not current:
        action_text = "Install ReRDP " + VERSION + " to /usr/lib/rerdp."
    elif current != VERSION:
        action_text = f"Update ReRDP {current} -> {VERSION}; sessions and settings stay."
    else:
        action_text = "Reinstall / repair ReRDP " + VERSION + " files."
    rows = [("ReRDP", action_text)]
    if plan["blocks"]:
        package_text = "\n".join(
            block["label"] + ": " + ", ".join(block["packages"]) for block in plan["blocks"])
    else:
        package_text = "No missing system packages."
    if plan.get("errors"):
        package_text = "Problem: " + "; ".join(plan["errors"])
    rows.append(("System packages", package_text))
    rows.append(("Desktops", ", ".join(plan.get("desktop_labels") or []) or "No desktop changes"))
    rows.append(("TigerVNC",
                 "Custom (includes ReRDP camera fixes)" if plan["patched"] else "Unmodified"))
    return rows


def summary_lines(plan):
    return [title + ": " + detail.replace("\n", "; ") for title, detail in summary_rows(plan)]


class RebootRequired(RuntimeError):
    pass


def _run_plan_elevated(plan, progress=None):
    import json
    import shutil
    import subprocess
    import tempfile
    sudo = shutil.which("sudo")
    if not sudo:
        raise RuntimeError("administrator rights are required (sudo not found)")
    holder = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    try:
        json.dump(plan, holder)
        holder.close()
        command = [sudo, "-n", "--", sys.executable, "-u",
                   os.path.join(HERE, "privileged.py"), holder.name]
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        message = ""
        for line in process.stdout:
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if "progress" in data and progress:
                index, total, label = data["progress"]
                progress(index, total, label)
            elif "error" in data:
                message = data["error"]
            elif "reboot" in data:
                message = data["reboot"]
        code = process.wait()
        stderr = process.stderr.read().strip()
    finally:
        try:
            os.unlink(holder.name)
        except OSError:
            pass
    if code == 3 and message:
        raise RebootRequired(message)
    if code != 0:
        if any(text in stderr for text in ("password is required", "terminal is required")):
            raise RuntimeError("administrator approval expired. Run ./install.sh again.")
        raise RuntimeError(message or (stderr.splitlines()[-1] if stderr else "installation failed"))
    return True


def run_plan(plan, progress=None):
    """Execute a plan as root. progress(i, total, label) is called before each step."""
    if os.geteuid() != 0:
        return _run_plan_elevated(plan, progress)
    import subprocess
    steps = plan["steps"]
    pkg_steps = [step for step in steps if step[0] == "pkg"]
    for index, step in enumerate(steps):
        kind = step[0]
        if kind == "pkg":
            label = step[2] if len(step) > 2 else "Installing packages"
            if progress:
                progress(index, len(steps), label)
            env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
            result = subprocess.run(step[1], env=env, capture_output=True, text=True)
            if result.returncode != 0:
                detail = (result.stderr or result.stdout or "").strip().splitlines()
                raise RuntimeError(detail[-1] if detail else "package command failed")
        elif kind == "uninstall":
            if progress:
                progress(index, len(steps), step[1])
            backend.installer.uninstall()
        else:
            if pkg_steps and plan.get("state", {}).get("atomic"):
                after = inspect_system()
                if after.get("missing") or not any(after.get("installed_desktops", {}).values()):
                    raise RebootRequired("Packages were layered with rpm-ostree. Reboot, then run ./install.sh again to finish installing ReRDP.")
            if progress:
                progress(index, len(steps), step[1])
            backend.installer.install_from_tree(ROOT)
            backend.installer.set_tigervnc_choice(plan["patched"])
    if progress:
        progress(len(steps), len(steps), "Finished")
    return True
