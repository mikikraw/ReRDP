"""`rerdp` with no arguments opens the window; with arguments it is a small command line."""
import argparse
import getpass
import os
import sys

from . import __version__, client
from . import validate as V


def cli(argv):
    if argv[:1] in (["cordial-compat"], ["cordial-shims"], ["revo"], ["cordial"], ["cordial-open"]):
        from . import cordial_compat
        try:
            if argv[:1] == ["cordial-shims"]:
                from . import cordial_profiles
                cordial_profiles.provision_shortcuts(os.path.expanduser("~"), os.getuid(), os.getgid())
                cordial_compat.ensure_user_shim()
                sys.exit(0)
            if argv[:1] == ["cordial-compat"]:
                sys.exit(cordial_compat.main(argv[1:]))
            if argv[:1] in (["cordial"], ["cordial-open"]):
                from . import cordial_profiles
                if cordial_profiles.client_mode(os.path.expanduser("~")) == "sober":
                    link = next((a for a in argv[1:]
                                 if a.startswith(("roblox:", "roblox-player:"))), None)
                    command = ["/usr/bin/flatpak", "run", "org.vinegarhq.Sober"]
                    if link:
                        command.append(link)
                    os.execv(command[0], command)
            profile = cordial_compat.selected_profile()
            if profile is None:
                quiet = "--no-ui" in argv[1:]
                if argv[:1] == ["revo"] or quiet:
                    target = "Revo" if argv[:1] == ["revo"] else "Cordial"
                    cordial_compat.desktop_error(
                        f"Choose a Cordial profile in this session's settings before starting {target}.")
                    sys.exit(1)
                from . import cordial_gui
                sys.exit(cordial_gui.run())
            if argv[:1] == ["revo"]:
                sys.exit(cordial_compat.main(["--profile", profile]))
            from . import cordial_launch
            args = ["--profile", profile]
            link = next((a for a in argv[1:] if a.startswith(("roblox:", "roblox-player:"))), None)
            if link:
                args += ["--uri", link]
            sys.exit(cordial_launch.main(args))
        except Exception as error:
            print(f"ReRDP: {error}", file=sys.stderr)
            cordial_compat.desktop_error(f"Could not start ReRDP Cordial: {error}")
            sys.exit(1)
    ap = argparse.ArgumentParser(prog="rerdp")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    sub.add_parser("version")
    sub.add_parser("rollback")
    c = sub.add_parser("create")
    c.add_argument("name")
    c.add_argument("--user")
    c.add_argument("--desktop", choices=list(V.DESKTOPS), default="mate")
    for v in ("start", "open"):
        sp = sub.add_parser(v)
        sp.add_argument("user")
        sp.add_argument("--clipboard", action="store_true", default=None, help="share the clipboard with the main desktop")
    for v in ("stop", "delete"):
        sub.add_parser(v).add_argument("user")
    u = sub.add_parser("update")
    u.add_argument("archive")
    sub.add_parser("cordial-profiles")
    cl = sub.add_parser("cordial-launch")
    cl.add_argument("--profile", required=True)
    cl.add_argument("--uri")
    cl.add_argument("--download", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "version":
            print(__version__)
        elif a.cmd == "list":
            for s in client.sessions():
                print(f"{s['name']:<20} {s['username']:<14} {s['desktop']:<5} {'running' if s['running'] else 'stopped'}")
        elif a.cmd == "create":
            user = a.user or client.generate_username()
            pw = getpass.getpass("Password for the new account: ")
            if pw != getpass.getpass("Again: "):
                sys.exit("passwords differ")
            client.create(a.name, user, pw, desktop=a.desktop)
            print(f"created '{a.name}' as account {user}")
        elif a.cmd == "start":
            client.start(a.user)
            client.open_viewer(a.user, clipboard=a.clipboard)
        elif a.cmd == "open":
            client.open_viewer(a.user, clipboard=a.clipboard)
        elif a.cmd == "stop":
            client.stop(a.user)
        elif a.cmd == "delete":
            if input(f"Delete account {a.user} and ITS HOME DIRECTORY? type yes: ") == "yes":
                client.delete(a.user)
        elif a.cmd == "update":
            r = client.update(a.archive)
            print(f"updated to {r['version']} (was {r['previous']}); sessions and settings were kept")
        elif a.cmd == "rollback":
            r = client.rollback()
            print(f"rolled back to {r['version']}")
        elif a.cmd == "cordial-profiles":
            from . import cordial_gui
            sys.exit(cordial_gui.run())
        elif a.cmd == "cordial-launch":
            from . import cordial_launch
            args = ["--profile", a.profile]
            if a.uri:
                args += ["--uri", a.uri]
            if a.download:
                args += ["--download"]
            sys.exit(cordial_launch.main(args))
    except client.HelperFailed as e:
        sys.exit(f"error: {e}")


def main():
    if len(sys.argv) > 1:
        cli(sys.argv[1:])
    else:
        from .gui import run
        sys.exit(run())


if __name__ == "__main__":
    main()
