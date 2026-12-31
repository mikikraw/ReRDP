#!/usr/bin/env python3
"""Place the Cordial-as-Sober launcher in this session account's menu and desktop.

Runs as the session account, so it needs no privileges and cannot follow a
planted symlink outside the home directory.
"""
import os
from pathlib import Path
import shutil
import subprocess

ENTRY = """[Desktop Entry]
Type=Application
Name=ReRDP Cordial
Comment=Launch the Cordial profile selected for this session
Exec=/usr/bin/rerdp cordial %u
Icon=applications-games
Terminal=false
Categories=Game;
MimeType=x-scheme-handler/roblox;x-scheme-handler/roblox-player;
"""

REVO = """[Desktop Entry]
Type=Application
Name=ReRDP Revolution Macro
Comment=Start Revo against the selected Cordial profile
Exec=/usr/bin/rerdp revo
Icon=applications-games
Terminal=false
Categories=Game;
"""

HIDDEN = {
    "org.vinegarhq.Sober.desktop": "[Desktop Entry]\nType=Application\nName=Sober\nNoDisplay=true\n",
    "io.github.luohoa97.Cordial.desktop": "[Desktop Entry]\nType=Application\nName=Cordial\nNoDisplay=true\n",
    "com.revolutionmacro.RevolutionMacro.desktop":
        "[Desktop Entry]\nType=Application\nName=Revolution Macro\nNoDisplay=true\n",
}


def safe_dir(path):
    path.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise OSError(f"{path} is not a plain folder")
    return path


def write(path, body):
    if path.is_symlink():
        return
    current = path.read_text() if path.exists() else ""
    if current != body:
        path.write_text(body)
        os.chmod(path, 0o755)
    if path.parent.name == "Desktop" and path.name.endswith(".desktop"):
        try:
            subprocess.run(["gio", "set", str(path), "metadata::trusted", "true"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        except OSError:
            pass


def main():
    home = Path.home()
    if home.is_symlink() or not home.is_dir():
        return 1
    bin_path = os.environ.get("RERDP_BIN") or "/usr/bin/rerdp"
    for relative in (".local/share/applications", "Desktop"):
        base = safe_dir(home / relative)
        write(base / "rerdp-cordial.desktop", ENTRY.replace("/usr/bin/rerdp", bin_path))
        write(base / "rerdp-revo.desktop", REVO.replace("/usr/bin/rerdp", bin_path))
    apps = safe_dir(home / ".local/share/applications")
    hidden = dict(HIDDEN)
    flatpak = shutil.which("flatpak")
    if flatpak:
        try:
            listed = subprocess.run([flatpak, "list", "--app", "--columns=application"],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    text=True, check=False, timeout=10).stdout
            for line in (listed or "").splitlines():
                app_id = line.strip()
                if app_id and ("revolutionmacro" in app_id.lower()
                               or "revolution-macro" in app_id.lower()
                               or "revolution.macro" in app_id.lower()):
                    hidden[app_id + ".desktop"] = ("[Desktop Entry]\nType=Application\n"
                                                   "Name=Revolution Macro\nNoDisplay=true\n")
        except (OSError, subprocess.SubprocessError):
            pass
    for name, body in hidden.items():
        write(apps / name, body)
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(Path.home() / ".local/share/applications")],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    if shutil.which("xdg-mime"):
        for scheme in ("x-scheme-handler/roblox", "x-scheme-handler/roblox-player"):
            subprocess.run(["xdg-mime", "default", "rerdp-cordial.desktop", scheme],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    if flatpak and shutil.which("notify-send"):
        missing = []
        if subprocess.run([flatpak, "info", "io.github.luohoa97.Cordial"], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode:
            missing.append("Cordial")
        revo = subprocess.run([flatpak, "list", "--app", "--columns=application"],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, check=False)
        names = (revo.stdout or "").lower()
        if not any(word in names for word in ("revolutionmacro", "revolution-macro", "revolution.macro")):
            missing.append("Revolution Macro")
        if missing:
            subprocess.run(["notify-send", "ReRDP",
                            "Not installed: " + ", ".join(missing) +
                            ". The ReRDP launchers need them."],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
