#!/usr/bin/env python3
"""Remove only the experimental helper; preserve diagnostic logs."""
import json
import os
from pathlib import Path
import pwd
import signal
import subprocess


def main():
    if os.geteuid():
        raise SystemExit("Run with sudo on the host")
    base = Path("/usr/local/lib/rerdp-inventory-wheel")
    accounts = json.loads(Path("/var/lib/rerdp/sessions.json").read_text())["sessions"]
    for session in accounts:
        account = pwd.getpwnam(session["username"])
        if account.pw_uid < 1000:
            continue
        for proc in Path("/proc").glob("[0-9]*"):
            try:
                args = (proc / "cmdline").read_bytes().split(b"\0")
                if proc.stat().st_uid == account.pw_uid and any(
                    str(base / name).encode() in args for name in ("panel.py", "helper.py")
                ):
                    os.kill(int(proc.name), signal.SIGTERM)
            except (OSError, ValueError):
                pass
        entry = str(Path(account.pw_dir) / ".config/autostart/rerdp-inventory-wheel.desktop")
        subprocess.run(["runuser", "-u", account.pw_name, "--", "python3", "-c",
                        "import pathlib,sys; pathlib.Path(sys.argv[1]).unlink(missing_ok=True)",
                        entry], check=True)
        print(f"{account.pw_name}: helper removed; diagnostic logs preserved")
    if base.is_symlink():
        raise SystemExit("Refusing symlink at helper install directory")
    for name in ("helper.py", "panel.py"):
        (base / name).unlink(missing_ok=True)
    if base.exists():
        try:
            base.rmdir()
        except OSError:
            print("Other files in helper directory preserved")


if __name__ == "__main__":
    main()
