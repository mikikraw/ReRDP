#!/usr/bin/env python3
"""Render fixture sessions on a private Xvfb/D-Bus; never touch real accounts."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from click_harness import TemporaryDisplay


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if not args.child:
        with TemporaryDisplay() as display, tempfile.TemporaryDirectory(prefix="rerdp-render-") as home:
            env = display.isolated_env(home)
            env["RERDP_SMOKE_DISPLAY"] = display.name
            return subprocess.run(
                ["dbus-run-session", "--config-file", os.path.join(home, "bus.conf"),
                 "--", sys.executable, str(Path(__file__).resolve()),
                 "--child", "--output-dir", str(output)], env=env, timeout=45).returncode
    assert os.environ["DISPLAY"] == os.environ["RERDP_SMOKE_DISPLAY"]
    assert os.environ["GDK_BACKEND"] == "x11" and not os.environ.get("WAYLAND_DISPLAY")
    sys.path.insert(0, str(ROOT / "src"))
    from rerdp import gui, client, preview, webhook, portals, camera, changelog
    from gi.repository import GdkX11, Gio, GLib

    exceptions = []

    def hook(*exc):
        exceptions.append(exc)
        sys.__excepthook__(*exc)
    sys.excepthook = hook

    def pump(condition):
        end = time.monotonic() + 8
        context = GLib.MainContext.default()
        while time.monotonic() < end:
            while context.pending():
                context.iteration(False)
            if exceptions:
                raise AssertionError(exceptions)
            if condition():
                return
            time.sleep(.02)
        raise AssertionError("render did not settle")

    def shot(window, name):
        pump(lambda: window.get_mapped() and window.get_width() > 0)
        # Allow a rendered frame, not merely allocation, before capturing.
        marker = []
        GLib.timeout_add(200, lambda: marker.append(True) or False)
        pump(lambda: marker)
        path = output / f"{name}.png"
        target = "root"
        if hasattr(window, "get_surface") and name != "quick-menu":
            target = str(GdkX11.X11Surface.get_xid(window.get_surface()))
        subprocess.run(["import", "-display", os.environ["DISPLAY"], "-window", target, str(path)],
                       check=True, timeout=5)
        print(path)

    fixtures = [dict(name=name, username=f"fixture{i}", desktop=desktop, running=running)
                for i, (name, desktop, running) in enumerate((
                    ("Main desktop", "mate", True), ("Macro workspace", "xfce", True),
                    ("Spare session", "mate", False)), 1)]
    frame = preview.Frame(1366, 768, b"\x23\x3f\x57\0" * (1366 * 768))
    usage = {"cpu_percent": 7.3, "memory_bytes": 1476395008,
             "runtime_seconds": {"fixture1": 4260, "fixture2": 1270},
             "per_session": {s["username"]: {"cpu_percent": 3.6, "memory_bytes": 738197504}
                             for s in fixtures if s["running"]}}
    with ExitStack() as mocks:
        for owner, name, value in (
            (client, "sessions", fixtures), (client, "calculate_session_usage", (usage, None)),
            (client, "render_nodes", []), (preview, "grab", frame), (camera, "decided", True),
            (camera, "status", {"active": False}), (changelog, "pending", ""),
            (webhook, "ensure_monitor", None), (portals, "schedule_recovery", None),
        ):
            mocks.enter_context(patch.object(owner, name, return_value=value))
        mocks.enter_context(patch.object(client, "call", side_effect=AssertionError("helper forbidden")))
        mocks.enter_context(patch.object(client, "open_viewer", side_effect=AssertionError("viewer forbidden")))
        app = gui.App()
        app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        app.activate()
        app.win.set_default_size(1000, 720)
        try:
            pump(lambda: app.win.get_mapped() and len(app.win._previews) == 3)
            xid = GdkX11.X11Surface.get_xid(app.win.get_surface())
            subprocess.run(["xdotool", "windowfocus", str(xid)], check=True)
            pump(app.win.is_active)
            app.win.refresh_previews()
            pump(lambda: app.win._previews["fixture1"][1].get_texture() is not None)
            shot(app.win, "sessions")
            card = app.win._cards["fixture1"]
            card.on_card_click(None, 1, 12, 12)
            pump(lambda: card.popover.get_mapped())
            shot(app.win, "quick-menu")
            card.popover.popdown()
            app.win.on_create()
            create = app.win.dialog
            shot(create.d, "create-session")
            create.d.close()
            app.on_settings()
            dialog = app.win.dialog
            for page in ("Graphics", "Webhook", "License", "Credits", "Other"):
                dialog.sidebar.select_row(dialog.sidebar.get_row_at_index(
                    list(dialog.pages).index(page)))
                shot(dialog.d, f"settings-{page.lower()}")
            dialog.d.close()
            app.win.open_session_settings(fixtures[0])
            session_dialog = app.win.dialog
            pages = []
            while (row := session_dialog.d.sidebar.get_row_at_index(len(pages))) is not None:
                pages.append(row.category)
            session_dialog.d.sidebar.select_row(
                session_dialog.d.sidebar.get_row_at_index(pages.index("Autostart")))
            shot(session_dialog.d, "session-autostart")
            app.win.dialog.d.close()
            app.apply_theme("white")
            shot(app.win, "sessions-light")
        finally:
            app.win.close()
            pump(lambda: not app.win._refreshing and not app.win._preview_pending)
            app.quit()
    assert not exceptions
    print("Rendered fixture UI only; real sessions and Discord were not accessed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
