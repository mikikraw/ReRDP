#!/usr/bin/env python3
"""ReRDP terminal installer (Python standard library only). Started by install.sh as root."""
import argparse
import ctypes
import os
import select
import shutil
import subprocess
import sys
import termios
import textwrap
import tty

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
from rerdp import installer

UTF = (sys.stdout.encoding or "").lower().startswith("utf")
COLOR = sys.stdout.isatty() and "NO_COLOR" not in os.environ
INTERACTIVE = sys.stdin.isatty() and sys.stdout.isatty()
OK, BAD, ARROW, DOT = ("✓", "✗", "❯", "•") if UTF else ("+", "x", ">", "*")
VERSION = open(os.path.join(ROOT, "VERSION")).read().strip()
CHANGED = False


def paint(code, s):
    return f"\033[{code}m{s}\033[0m" if COLOR else s


def fg(n, s):
    return paint(f"38;5;{n}", s)


bold = lambda s: paint("1", s)
dim = lambda s: paint("2", s)
red = lambda s: fg(203, s)
green = lambda s: fg(114, s)
yellow = lambda s: fg(221, s)

_R = [" ____  ", "|  _ \\ ", "| |_) |", "|  _ < ", "|_| \\_\\", "       "]
_e = ["      ", "  ___ ", " / _ \\", "|  __/", " \\___|", "      "]
_D = [" ____  ", "|  _ \\ ", "| | | |", "| | | |", "| |_/ /", "|____/ "]
_P = [" _____ ", "|  __  |", "| |__) |", "|  ___/ ", "| |     ", "|_|     "]
LOGO = ["".join(g[i] for g in (_R, _e, _R, _D, _P)) for i in range(6)]
GRADIENT = [75, 69, 63, 99, 135, 171]


class Cancelled(Exception):
    pass


def banner(sub="Independent desktop sessions, one account each"):
    if COLOR and INTERACTIVE:
        sys.stdout.write("\033[2J\033[H")
    print()
    for i, line in enumerate(LOGO):
        print("  " + fg(GRADIENT[i], line))
    print("  " + dim(f"{sub}   {DOT}   v{VERSION}"))
    print("  " + dim("─" * 60 if UTF else "-" * 60))
    print()


def read_key():
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        ch = os.read(fd, 1)
        if ch == b"\x1b":
            if select.select([fd], [], [], 0.05)[0]:
                return {b"[A": "up", b"[B": "down", b"OA": "up", b"OB": "down"}.get(os.read(fd, 2), "esc")
            return "esc"
        if ch in (b"\r", b"\n"):
            return "enter"
        if ch == b"\x03":
            raise KeyboardInterrupt
        return ch.decode(errors="ignore")
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def menu(title, options, default=0):
    """options: [(label, detail)]. Up/Down (or j/k) and Enter; a number picks directly; q cancels."""
    print("  " + bold(title))
    print()
    n = len(options)
    if not INTERACTIVE:
        print(f"  (no terminal, choosing: {options[default][0]})\n")
        return default
    sel = default

    def draw(first):
        if not first:
            sys.stdout.write(f"\033[{n + 1}A")
        for i, (label, detail) in enumerate(options):
            if i == sel:
                line = f"  {fg(213, ARROW)} {bold(fg(255, label))}" + (f"  {dim(detail)}" if detail else "")
            else:
                line = f"    {label}" + (f"  {dim(detail)}" if detail else "")
            sys.stdout.write(line + "\033[K\n")
        sys.stdout.write("  " + dim("Up/Down to move, Enter to select, q to quit") + "\033[K\n")
        sys.stdout.flush()

    def collapse():
        sys.stdout.write(f"\033[{n + 3}A\033[J  {dim(title)}  {green(ARROW)} {bold(options[sel][0])}\n\n")

    sys.stdout.write("\033[?25l")
    try:
        draw(True)
        while True:
            k = read_key()
            if k in ("up", "k"):
                sel = (sel - 1) % n
            elif k in ("down", "j"):
                sel = (sel + 1) % n
            elif k == "enter" or (k.isdigit() and 1 <= int(k) <= n):
                if k != "enter":
                    sel = int(k) - 1
                collapse()
                return sel
            elif k in ("q", "esc"):
                raise Cancelled
            draw(False)
    finally:
        sys.stdout.write("\033[?25h")



def os_release():
    d = {}
    try:
        for line in open("/etc/os-release"):
            k, _, v = line.partition("=")
            d[k] = v.strip().strip('"')
    except OSError:
        pass
    return d


def distro_ids(release=None):
    """Return the exact distro tokens from os-release's ID and ID_LIKE fields."""
    rel = os_release() if release is None else release
    return {part.lower() for key in ("ID", "ID_LIKE") for part in rel.get(key, "").split()}


def package_manager_command(pm, which=None):
    """Return the available executable for a manager family (dnf also covers dnf5)."""
    which = shutil.which if which is None else which
    commands = {"dnf": ("dnf", "dnf5"), "pacman": ("pacman",), "apt": ("apt-get", "apt")}
    return next((cmd for cmd in commands.get(pm, ()) if which(cmd)), None)


FEDORA_IDS = {"fedora", "rhel", "centos", "rocky", "almalinux", "ol", "amzn",
              "nobara", "ultramarine", "bazzite", "bluefin", "aurora", "silverblue",
              "kinoite", "sericea", "onyx"}
ARCH_IDS = {"arch", "manjaro", "endeavouros", "cachyos", "garuda", "artix"}
DEBIAN_IDS = {"debian", "ubuntu", "linuxmint", "pop", "elementary", "zorin", "kali"}
ATOMIC_IDS = {"bazzite", "bluefin", "aurora", "silverblue", "kinoite", "sericea", "onyx"}


def atomic_system(release=None, which=None, exists=None):
    """True on rpm-ostree based Fedora atomic variants (Bazzite, Silverblue, Kinoite, ...)."""
    rel = os_release() if release is None else release
    ids = distro_ids(rel)
    variant = str(rel.get("VARIANT_ID", "")).lower()
    if ids & ATOMIC_IDS or variant in ATOMIC_IDS:
        return True
    exists = os.path.exists if exists is None else exists
    if exists("/run/ostree-booted"):
        return True
    which = shutil.which if which is None else which
    return bool(which("rpm-ostree")) and not bool(which("dnf") or which("dnf5"))


def package_manager(release=None, which=None):
    """Detect the manager from distro identity; never substitute another manager on known distros."""
    which = shutil.which if which is None else which
    ids = distro_ids(release)
    if ids & FEDORA_IDS:
        family = "dnf"
    elif ids & ARCH_IDS:
        family = "pacman"
    elif ids & DEBIAN_IDS:
        family = "apt"
    else:
        family = next((pm for pm in ("dnf", "pacman", "apt")
                       if package_manager_command(pm, which)), None)
    return family if family and package_manager_command(family, which) else None


def packages_for(check_name, pm, packages, release=None):
    """Resolve package names that changed across supported releases."""
    rel = os_release() if release is None else release
    ids = distro_ids(rel)
    if check_name == "VNC server (Xvnc)" and pm == "dnf" and (ids & FEDORA_IDS):
        try:
            major = int(rel.get("VERSION_ID", "0").split(".", 1)[0])
        except ValueError:
            major = 0
        if major >= 44:
            return ["tigervnc-x11-server"]
    return list(packages)


SIMULATED_MISSING = set()


def have(cmd):
    return cmd not in SIMULATED_MISSING and shutil.which(cmd) is not None


def flatpak_spawn_ok():
    """Find the Flatpak host bridge even when a distro installs it outside /usr/bin."""
    if "flatpak-spawn" in SIMULATED_MISSING:
        return False
    for path in ("/usr/bin/flatpak-spawn", "/usr/local/bin/flatpak-spawn",
                 "/usr/libexec/flatpak-xdg-utils/flatpak-spawn",
                 "/usr/lib/flatpak-xdg-utils/flatpak-spawn",
                 "/usr/libexec/flatpak-spawn"):
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return True
    if shutil.which("flatpak-spawn"):
        return True
    if shutil.which("dpkg-query"):
        try:
            listed = subprocess.run(["dpkg-query", "-L", "flatpak-xdg-utils"],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    text=True, check=False, timeout=5).stdout
            for line in (listed or "").splitlines():
                if os.path.basename(line.strip()) == "flatpak-spawn" \
                        and os.path.isfile(line.strip()) and os.access(line.strip(), os.X_OK):
                    return True
        except (OSError, subprocess.SubprocessError):
            pass
    return False


def adw_ok():
    if "gtk" in SIMULATED_MISSING:
        return False
    code = ("import gi; gi.require_version('Gtk','4.0'); gi.require_version('Adw','1'); "
            "from gi.repository import Adw; assert (Adw.get_major_version(), Adw.get_minor_version()) >= (1, 5)")
    return subprocess.run([installer.PY, "-c", code], capture_output=True).returncode == 0


def cmd_check(cmd):
    return lambda: have(cmd)


def lib_check(name):
    """True when a runtime shared library can actually be loaded."""
    def check():
        try:
            ctypes.CDLL(name)
            return True
        except OSError:
            return False
    return check


CHECKS = [
    ("GTK 4 + libadwaita 1.5 for Python", adw_ok,
     {"dnf": ["python3-gobject", "gtk4", "libadwaita"], "pacman": ["python-gobject", "gtk4", "libadwaita"],
      "apt": ["python3-gi", "gir1.2-gtk-4.0", "gir1.2-adw-1"]}),
    ("VNC server (Xvnc)", cmd_check("Xvnc"), {"dnf": ["tigervnc-server-minimal"], "pacman": ["tigervnc"], "apt": ["tigervnc-standalone-server"]}),
    ("VNC viewer", cmd_check("vncviewer"), {"dnf": ["tigervnc"], "pacman": ["tigervnc"], "apt": ["tigervnc-viewer"]}),
    ("VNC runtime libraries (Xft, Xinerama, XRandR, fontconfig, libxcvt, crypto)",
     lambda: all(lib_check(n)() for n in ("libXft.so.2", "libXinerama.so.1", "libXrandr.so.2",
                                         "libfontconfig.so.1", "libxcvt.so.0", "libcrypto.so.3")),
     {"dnf": ["libXft", "libXinerama", "libXrandr", "fontconfig", "libxcvt", "openssl-libs"],
      "pacman": ["libxft", "libxinerama", "libxrandr", "fontconfig", "libxcvt", "openssl"],
      "apt": ["libxft2", "libxinerama1", "libxrandr2", "libfontconfig1", "libxcvt0", "libssl3"]}),
    ("xauth", cmd_check("xauth"), {"dnf": ["xorg-x11-xauth"], "pacman": ["xorg-xauth"], "apt": ["xauth"]}),
    ("xdpyinfo", cmd_check("xdpyinfo"), {"dnf": ["xdpyinfo"], "pacman": ["xorg-xdpyinfo"], "apt": ["x11-utils"]}),
    ("Flatpak", cmd_check("flatpak"), {"dnf": ["flatpak"], "pacman": ["flatpak"], "apt": ["flatpak"]}),
    ("Flatpak host bridge", flatpak_spawn_ok,
     {"dnf": ["flatpak-spawn"], "pacman": ["flatpak-xdg-utils"], "apt": ["flatpak-xdg-utils"]}),
    ("Cordial window masking (xdotool)", cmd_check("xdotool"),
     {"dnf": ["xdotool"], "pacman": ["xdotool"], "apt": ["xdotool"]}),
    ("Cordial window properties (xprop)", cmd_check("xprop"),
     {"dnf": ["xprop"], "pacman": ["xorg-xprop"], "apt": ["x11-utils"]}),
    ("Cordial window ownership (XRes)", lib_check("libXRes.so.1"),
     {"dnf": ["libXres"], "pacman": ["libxres"], "apt": ["libxres1"]}),
    ("URL opener (xdg-open)", cmd_check("xdg-open"),
     {"dnf": ["xdg-utils"], "pacman": ["xdg-utils"], "apt": ["xdg-utils"]}),
    ("setfacl", cmd_check("setfacl"), {"dnf": ["acl"], "pacman": ["acl"], "apt": ["acl"]}),
    ("mcookie", cmd_check("mcookie"), {"dnf": ["util-linux"], "pacman": ["util-linux"], "apt": ["util-linux"]}),
    ("D-Bus session launcher", cmd_check("dbus-run-session"), {"dnf": ["dbus-daemon"], "pacman": ["dbus"], "apt": ["dbus-daemon"]}),
    ("polkit (pkexec)", cmd_check("pkexec"), {"dnf": ["polkit"], "pacman": ["polkit"], "apt": ["pkexec"]}),
    ("openssl", cmd_check("openssl"), {"dnf": ["openssl"], "pacman": ["openssl"], "apt": ["openssl"]}),
]
DESKTOPS = {
    "mate": ("MATE", ("mate-session", "marco", "mate-panel", "caja"), {
        "dnf": ["mate-session-manager", "marco", "mate-panel", "mate-terminal", "caja", "mate-settings-daemon",
                "mate-control-center", "mate-applets", "mate-polkit"],
        "pacman": ["caja", "marco", "mate-control-center", "mate-desktop", "mate-icon-theme", "mate-menus",
                   "mate-notification-daemon", "mate-panel", "mate-polkit", "mate-session-manager",
                   "mate-settings-daemon", "mate-terminal"],
        "apt": ["mate-desktop-environment-core"]}),
    "xfce": ("Xfce", ("xfce4-session", "xfwm4"), {
        "dnf": ["xfce4-session", "xfwm4", "xfce4-panel", "xfdesktop", "xfce4-settings", "xfce4-terminal", "Thunar"],
        "pacman": ["thunar", "xfce4-panel", "xfce4-session", "xfce4-settings", "xfce4-terminal", "xfdesktop", "xfwm4"],
        "apt": ["xfce4-session", "xfwm4", "xfce4-panel", "xfdesktop4", "xfce4-settings", "xfce4-terminal", "thunar"]}),
    "cinnamon": ("Cinnamon", ("cinnamon-session", "cinnamon"), {
        "dnf": ["cinnamon-session", "cinnamon", "muffin", "cinnamon-desktop",
                "cinnamon-settings-daemon", "cinnamon-control-center", "nemo", "gnome-terminal"],
        "pacman": ["cinnamon-session", "cinnamon", "muffin", "cinnamon-desktop",
                   "cinnamon-settings-daemon", "cinnamon-control-center", "nemo", "gnome-terminal"],
        "apt": ["cinnamon-core"]}),
    "lxqt": ("LXQt", ("lxqt-session",), {
        "dnf": ["lxqt-session", "lxqt-panel", "lxqt-runner", "lxqt-config", "lxqt-globalkeys",
                "openbox", "qterminal", "pcmanfm-qt"],
        "pacman": ["lxqt-session", "lxqt-panel", "lxqt-runner", "lxqt-config", "lxqt-globalkeys",
                   "openbox", "qterminal", "pcmanfm-qt"],
        "apt": ["lxqt-core"]}),
}


def install_cmd(pm, pkgs, atomic=False):
    command = package_manager_command(pm)
    if pm == "dnf" and atomic:
        return ["rpm-ostree", "install", "--idempotent", "--allow-inactive", "--apply-live", *pkgs]
    if pm == "dnf":
        return [command or "dnf", "install", "-y", "--setopt=install_weak_deps=False", *pkgs]
    if pm == "pacman":
        return [command or "pacman", "-S", "--needed", "--noconfirm", *pkgs]
    return [command or "apt-get", "install", "-y", "--no-install-recommends", *pkgs]


def display_manager():
    p = "/etc/systemd/system/display-manager.service"
    return os.path.realpath(p) if os.path.lexists(p) else None


def run_cmd(cmd, dry):
    print("  " + dim("$ " + " ".join(cmd)) + "\n")
    if dry:
        print("  " + yellow("[dry run] not executed") + "\n")
        return 0
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
    return subprocess.run(cmd, env=env).returncode



def show_checks(pm):
    missing = []
    rel = os_release()
    for name, check, pk in CHECKS:
        good = check()
        print(f"   {green(OK) if good else red(BAD)}  {name}" + ("" if good else dim("   missing")))
        if not good:
            missing.append((name, packages_for(name, pm, pk.get(pm, []), rel)))
    print()
    desk = {k: all(map(have, v[1])) for k, v in DESKTOPS.items()}
    for k, (label, _cmds, _pk) in DESKTOPS.items():
        print(f"   {green(OK) if desk[k] else dim('-')}  Desktop: {label}" + ("" if desk[k] else dim("   not installed")))
    print()
    return missing, desk


def pause(msg="Press Enter to continue"):
    if INTERACTIVE:
        input("  " + dim(msg))


def do_install(args):
    global CHANGED
    pm = package_manager()
    rel = os_release()
    banner()
    # Demo install: always behave like a first install, even when ReRDP is already there.
    existing = None if os.environ.get("RERDP_DEMO_INSTALL") == "1" else installer.current_version()
    pm_cmd = package_manager_command(pm) if pm else None
    atomic = atomic_system(rel)
    manager_label = "rpm-ostree (atomic)" if atomic and pm == "dnf" else (pm_cmd or "not found")
    print(f"  System: {rel.get('PRETTY_NAME', 'Linux')}   Package manager: {manager_label}")
    print()
    if existing:
        label = f"Reinstall {VERSION}" if existing == VERSION else f"Update {existing} to {VERSION}"
        print(f"  ReRDP {existing} is installed here.\n")
        pick = menu("What would you like to do?", [(label, "keeps your sessions, accounts and settings"),
                                                   ("Uninstall ReRDP", "sessions and accounts are kept"), ("Quit", "")])
        if pick == 1:
            return do_uninstall(args)
        if pick == 2:
            raise Cancelled
        banner()
    print("  " + bold("Checking your system") + "\n")
    missing, desk = show_checks(pm)
    if args.check:
        return 0 if not missing and any(desk.values()) else 1
    if pm is None:
        print("  " + red("No supported package manager found (dnf, pacman or apt).") + "\n")
        if missing:
            return 1
    plan = []
    if missing:
        pkgs = sorted({p for _n, ps in missing for p in ps})
        print("  " + yellow(f"{len(missing)} required item(s) are missing.") + " To install: " + ", ".join(pkgs) + "\n")
        if args.yes:
            pick = 0
        else:
            pick = menu("Install the missing items now?", [("Yes, install them", "recommended"),
                                                           ("No, show me the command and stop", "")])
        if pick == 1:
            print("  " + " ".join(install_cmd(pm, pkgs)) + "\n")
            return 1
        plan.append(("required components", pkgs))
    want = args.desktop
    installed = [k for k, v in desk.items() if v]
    if want is None:
        if not installed:
            pick = menu("Which desktop should your sessions use?",
                        [("MATE", "recommended, classic and stable"), ("Xfce", "light"),
                         ("Cinnamon", "for non-advanced Linux users"), ("LXQt", "very very light"),
                         ("All", "install every supported desktop")])
            want = ["mate", "xfce", "cinnamon", "lxqt", "all"][pick]
        elif len(installed) == 1 and not args.yes:
            other = "xfce" if installed[0] == "mate" else "mate"
            pick = menu(f"{DESKTOPS[installed[0]][0]} is installed. Add {DESKTOPS[other][0]} too?",
                        [("No, keep what I have", "recommended"), (f"Yes, install {DESKTOPS[other][0]}", "")])
            want = other if pick == 1 else "none"
        else:
            want = "none"
    targets = (list(DESKTOPS) if want == "all" else
               ["mate", "xfce"] if want == "both" else
               [want] if want in DESKTOPS else [])
    for k in targets:
        if not desk.get(k):
            plan.append((DESKTOPS[k][0] + " desktop", DESKTOPS[k][2].get(pm, [])))
    banner()
    print("  " + bold("Ready to install") + "\n")
    cmds = []
    if plan and pm == "apt":
        cmds.append([package_manager_command(pm) or "apt-get", "update"])
    if plan and atomic and pm == "dnf":
        print("  " + yellow("Atomic system detected. Missing packages will be layered with rpm-ostree.") + "\n")
    for _what, pk in plan:
        cmds.append(install_cmd(pm, pk, atomic=atomic))
    width = max(50, min(shutil.get_terminal_size((100, 24)).columns - 6, 100))
    for c in cmds:
        print(textwrap.fill("$ " + " ".join(c), width=width, initial_indent="   ", subsequent_indent="       ", break_long_words=False))
    print(f"   {dim('$')} install ReRDP {VERSION} into {installer.LIB}  (keeps your sessions and settings)\n")
    patched = True
    if not args.yes:
        print("  " + bold("TigerVNC build") + "\n")
        patched = menu("Use the official TigerVNC build or the patched one?", [
            ("Patched", "recommended - fixes the game camera; falls back if a system update breaks it"),
            ("Official", "camera issue is not fixed, more stable")]) == 0
        print()
    if not args.yes and menu("Go ahead?", [("Install", ""), ("Cancel", "nothing will be changed")]) == 1:
        raise Cancelled
    dm_before = display_manager()
    for c in cmds:
        rc = run_cmd(c, args.dry_run)
        if rc != 0:
            print("  " + red(f"That command failed (exit {rc}).") + " Nothing of ReRDP was installed yet.")
            if pm == "pacman":
                print("  " + dim("On Arch, try 'pacman -Syu' first if the package database is out of date."))
            return 1
        CHANGED = True
    if args.dry_run:
        print("  " + yellow("Dry run finished. ReRDP itself was not installed.") + "\n")
        return 0
    if not args.yes or not os.path.exists(installer.TIGERVNC_CHOICE):
        installer.set_tigervnc_choice(patched)
    if cmds:
        print("  " + bold("Re-checking") + "\n")
        missing, desk = show_checks(pm)
        if missing or not any(desk.values()):
            if atomic and pm == "dnf":
                print("  " + yellow("Packages were layered with rpm-ostree. Reboot, then run ./install.sh again "
                                    "to finish installing ReRDP.") + "\n")
                return 0
            print("  " + red("Something is still missing, so ReRDP was not installed.") + "\n")
            if any(name.startswith("GTK 4 + libadwaita") for name, _pkgs in missing):
                print("  " + yellow("ReRDP needs libadwaita 1.5 or newer. Check that your distro's enabled repositories provide it.") + "\n")
            return 1
    print("  " + bold("Installing ReRDP") + "\n")
    for text, fn in (("Copying the application files and checking they load", lambda: installer.install_from_tree(ROOT)),):
        sys.stdout.write(f"   ..  {text}")
        sys.stdout.flush()
        fn()
        CHANGED = True
        print(f"\r   {green(OK)}  {text}")
    print(f"   {green(OK)}  Helpers, polkit rules, menu entry and launcher installed")
    dm_after = display_manager()
    if dm_before != dm_after:
        print("  " + yellow("The login manager setting changed during the install; restoring it."))
        try:
            os.unlink("/etc/systemd/system/display-manager.service")
            if dm_before:
                os.symlink(dm_before, "/etc/systemd/system/display-manager.service")
        except OSError as e:
            print("  " + red(f"Could not restore it automatically: {e}"))
    if dm_before == dm_after:
        print(f"   {green(OK)}  Your login manager and GNOME session were not touched\n")
    else:
        print()
    print("  " + green(bold(f"ReRDP {VERSION} is installed.")) + "\n")
    print("    Open it from your applications menu (ReRDP), or run:  " + bold("rerdp"))
    print("    Update later:   ReRDP  >  menu  >  Settings  >  Update from a file")
    print("    Uninstall:      ./install.sh --uninstall   (your sessions and accounts are kept)\n")
    return 0


def do_uninstall(args):
    global CHANGED
    banner("Uninstall")
    if installer.current_version() is None:
        print("  ReRDP is not installed.\n")
        return 0
    running = []
    try:
        from rerdp.registry import Registry, probe
        for s in Registry("/var/lib/rerdp").load():
            if probe(f"/run/rerdp/{s['username']}/vnc.sock"):
                running.append(s["name"])
    except Exception:
        pass
    if running:
        print("  " + yellow("These sessions are running: " + ", ".join(running)))
        print("  " + "They keep running, but without ReRDP you can no longer stop them from here. Stop them first.\n")
    print("  " + "This removes the application only. Your sessions, their accounts and home folders, and your settings stay.\n")
    if not args.yes and menu("Uninstall ReRDP?", [("Cancel", ""), ("Uninstall", "")]) == 0:
        raise Cancelled
    r = installer.uninstall()
    CHANGED = True
    print(f"   {green(OK)}  Removed {r['removed']} files and the application folder")
    print("  " + dim("To also delete the session accounts, delete each session in ReRDP before uninstalling.") + "\n")
    return 0


def main():
    ap = argparse.ArgumentParser(prog="install.sh", description="ReRDP installer")
    ap.add_argument("--uninstall", action="store_true", help="remove the application (sessions and accounts are kept)")
    ap.add_argument("--check", action="store_true", help="only report what is missing")
    ap.add_argument("--yes", action="store_true", help="no questions: install what is missing, MATE if no desktop exists")
    ap.add_argument("--desktop", choices=["mate", "xfce", "cinnamon", "lxqt", "both", "all", "none"], help="which desktop to install if missing")
    ap.add_argument("--dry-run", action="store_true", help="show the package commands without running them")
    ap.add_argument("--simulate-missing", default="", help="testing aid: pretend these commands are missing")
    args = ap.parse_args()
    SIMULATED_MISSING.update(x for x in args.simulate_missing.split(",") if x)
    if os.geteuid() != 0:
        sys.exit("run as root (use ./install.sh)")
    if not INTERACTIVE and not (args.yes or args.check or args.dry_run):
        sys.exit("no terminal: add --yes to install without questions, or run this in a terminal")
    os.umask(0o022)
    try:
        if args.uninstall:
            return do_uninstall(args)
        if args.yes and args.desktop is None:
            args.desktop = None
        return do_install(args)
    except Cancelled:
        print("  " + (yellow("Cancelled. Some steps had already run.") if CHANGED else "Cancelled. Nothing was changed.") + "\n")
        return 1
    except KeyboardInterrupt:
        print("\n  " + (yellow("Interrupted. Some steps had already run.") if CHANGED else "Interrupted. Nothing was changed.") + "\n")
        return 1
    except installer.InstallError as e:
        print("  " + red("Install failed: " + str(e)) + "\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
