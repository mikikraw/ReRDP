"""Rendered libadwaita checks using real XTest pointer events on an isolated display."""
from contextlib import ExitStack
import importlib.util
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from click_harness import TemporaryDisplay, available


@unittest.skipUnless(available() and shutil.which("dbus-run-session")
                     and importlib.util.find_spec("gi"), "needs GTK bindings and X11 test tools")
class GuiUI(unittest.TestCase):
    def run_child(self, mode):
        with TemporaryDisplay() as display, tempfile.TemporaryDirectory(prefix=f"rerdp-adw-{mode}-") as home:
            env = display.isolated_env(home)
            env.update(RERDP_TEST_DISPLAY=display.name, RERDP_TEST_XVFB_PID=str(display.proc.pid))
            process = subprocess.Popen(
                ["dbus-run-session", "--config-file", os.path.join(home, "bus.conf"),
                 "--", sys.executable, str(Path(__file__).resolve()), "--child", mode],
                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
            try:
                stdout, stderr = process.communicate(timeout=90)
                self.assertEqual(process.returncode, 0, stdout + stderr)
                self.assertIn("GUI checks passed", stdout)
                self.assertNotIn("Traceback", stderr)
                self.assertNotIn("Gtk-CRITICAL", stderr)
            finally:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.communicate(timeout=5)


    def test_cards_menu_and_previews(self):
        self.run_child("main")

    def test_dialogs_settings_and_webhook(self):
        self.run_child("dialogs")


def _setup():
    expected = os.environ.get("RERDP_TEST_DISPLAY")
    command = Path("/proc", os.environ.get("RERDP_TEST_XVFB_PID", "invalid"), "cmdline").read_bytes()
    argv = command.decode().split("\0")
    assert expected and expected == os.environ.get("DISPLAY")
    assert Path(argv[0]).name == "Xvfb" and expected in argv
    assert os.environ.get("GDK_BACKEND") == "x11" and not os.environ.get("WAYLAND_DISPLAY")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    gi.require_version("GdkX11", "4.0")
    from gi.repository import Gdk, GdkX11, Gio, GLib, Gtk
    from rerdp import camera, client, gui, portals, preview, settings, webhook
    Gtk.init()
    assert Gdk.Display.get_default().get_name() == expected
    exceptions = []

    def hook(*exc):
        exceptions.append(exc)
        sys.__excepthook__(*exc)
    sys.excepthook = hook
    return Gdk, GdkX11, Gio, GLib, Gtk, camera, client, gui, portals, preview, settings, webhook, exceptions


def _pump_until(condition, exceptions, timeout=10):
    end = time.monotonic() + timeout
    context = _GLib.MainContext.default()
    while time.monotonic() < end:
        while context.pending():
            context.iteration(False)
        if exceptions:
            raise AssertionError(f"GTK callback exception: {exceptions[0]}")
        if condition():
            return
        time.sleep(0.01)
    raise AssertionError("GUI state did not settle")


# Filled by _setup_display so helpers can use the modules.
_Gdk = _GdkX11 = _Gtk = _GLib = None


def _click(widget, exceptions):
    _pump_until(lambda: widget.is_sensitive() and widget.get_mapped() and widget.get_width() > 0, exceptions)
    root = widget.get_root()
    ok, bounds = widget.compute_bounds(root)
    assert ok
    surface = root.get_surface()
    xid = _GdkX11.X11Surface.get_xid(surface)
    geometry = subprocess.run(["xdotool", "getwindowgeometry", "--shell", str(xid)],
                              check=True, timeout=5, capture_output=True, text=True).stdout
    position = dict(line.split("=", 1) for line in geometry.splitlines() if "=" in line)
    abs_x, abs_y = int(position["X"]), int(position["Y"])
    # The X surface includes client-side shadow margins; widget (0,0) is inset.
    inset_x = max(0, (surface.get_width() - root.get_width()) // 2)
    inset_y = max(0, (surface.get_height() - root.get_height()) // 2)
    screen_x = abs_x + inset_x + int(bounds.get_x() + bounds.get_width() / 2)
    screen_y = abs_y + inset_y + int(bounds.get_y() + bounds.get_height() / 2)
    subprocess.run(["xdotool", "mousemove", "--sync", str(screen_x), str(screen_y), "click", "1"],
                   check=True, timeout=5, capture_output=True)


def _widgets(root):
    yield root
    child = root.get_first_child()
    while child:
        yield from _widgets(child)
        child = child.get_next_sibling()


def _action(root, title):
    return next(w for w in _widgets(root)
                if w.__class__.__name__ == "ActionRow" and w.get_title() == title)


def _button(root, *, label=None, tooltip=None):
    if label is not None:
        for widget in _widgets(root):
            if isinstance(widget, _Gtk.Button):
                if any(isinstance(child, _Gtk.Label) and child.get_label() == label
                       for child in _widgets(widget)):
                    return widget
                if widget.get_label() == label:
                    return widget
        raise AssertionError(f"button not found: {label}")
    return next(w for w in _widgets(root) if isinstance(w, _Gtk.Button)
                and (tooltip is None or w.get_tooltip_text() == tooltip))


def _fake_usage(sessions):
    return ({"cpu_percent": 7.3, "memory_bytes": 1476395008,
             "runtime_seconds": {s["username"]: 65.0 for s in sessions if s["running"]},
             "per_session": {s["username"]: {"cpu_percent": 3.5, "memory_bytes": 704643072,
                                             "gpu_percent": 12, "vram_bytes": 512 * 1024 ** 2}
                             for s in sessions if s["running"]},
             "gpu": {"gpu_percent": 12, "vram_used": 1024 ** 3, "vram_total": 4 * 1024 ** 3},
             "gpu_percent": 12}, None)


def _patches(sessions, mocks, client, camera, webhook, portals, preview, gui):
    import json as _json
    from rerdp import settings as _settings
    box = {"state": _settings.load()}
    box["state"]["eula_seen"] = True
    box["state"]["diagnostics_asked"] = True
    box["state"]["discord_notice_seen"] = True
    mocks.enter_context(patch.object(_settings, "load",
                                     side_effect=lambda: _json.loads(_json.dumps(box["state"]))))
    mocks.enter_context(patch.object(_settings, "save",
                                     side_effect=lambda state: box.update(state=_json.loads(_json.dumps(state)))))
    mocks.enter_context(patch.object(client, "sessions", side_effect=lambda: [dict(s) for s in sessions]))
    mocks.enter_context(patch.object(client, "calculate_session_usage",
                                     side_effect=lambda ss, previous=None, **kw: _fake_usage(ss)))
    mocks.enter_context(patch.object(client, "gpu_usage", return_value={
        "gpu_percent": 12, "vram_used": 1024 ** 3, "vram_total": 4 * 1024 ** 3, "per_pid": {}}))
    mocks.enter_context(patch.object(client, "call", side_effect=AssertionError("helper forbidden")))
    mocks.enter_context(patch.object(client, "open_viewer", side_effect=AssertionError("viewer forbidden")))
    mocks.enter_context(patch.object(preview, "grab", return_value=preview.Frame(16, 9, b"\x30\x80\xc0\0" * 144)))
    mocks.enter_context(patch.object(camera, "decided", return_value=True))
    mocks.enter_context(patch.object(camera, "preference", return_value="patched"))
    mocks.enter_context(patch.object(camera, "status", return_value={"active": True}))
    mocks.enter_context(patch.object(webhook, "ensure_monitor"))
    mocks.enter_context(patch.object(webhook, "deliver", side_effect=AssertionError("Discord forbidden")))
    mocks.enter_context(patch.object(portals, "schedule_recovery"))


def main_child():
    global _Gdk, _GdkX11, _Gtk, _GLib
    (Gdk, GdkX11, Gio, GLib, Gtk, camera, client, gui, portals, preview,
     settings, webhook, exceptions) = _setup()
    _Gdk, _GdkX11, _Gtk, _GLib = Gdk, GdkX11, Gtk, GLib
    sessions = [
        dict(name="Main desktop", username="rt1", desktop="mate", running=True),
        dict(name="Macro workspace", username="rt2", desktop="xfce", running=True),
        dict(name="Spare session", username="rt3", desktop="mate", running=False),
    ]
    started = Mock(side_effect=lambda user: [s.update(running=True) for s in sessions if s["username"] == user])
    stopped = Mock(side_effect=lambda user: [s.update(running=False) for s in sessions if s["username"] == user])
    with ExitStack() as mocks:
        _patches(sessions, mocks, client, camera, webhook, portals, preview, gui)
        mocks.enter_context(patch.object(client, "start", started))
        mocks.enter_context(patch.object(client, "stop", stopped))
        app = gui.App()
        app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        app.activate()
        try:
            win = app.win
            _pump_until(lambda: app._changelog_dialog.get_mapped(), exceptions)
            _click(_button(app._changelog_dialog, label="Got it"), exceptions)
            _pump_until(lambda: not app._changelog_dialog.get_mapped(), exceptions)
            _pump_until(lambda: win.get_mapped() and not win._refreshing and len(win._cards) == 3, exceptions)
            xid = GdkX11.X11Surface.get_xid(win.get_surface())
            subprocess.run(["xdotool", "windowfocus", str(xid)], check=True, timeout=5, capture_output=True)
            _pump_until(lambda: win.is_active(), exceptions)
            win.is_active = lambda: True

            assert isinstance(win.list, Gtk.Grid)
            assert win._cards["rt1"].get_width() <= 330
            first, second = win._cards["rt1"], win._cards["rt2"]
            _pump_until(lambda: first.get_width() > 0 and second.get_width() > 0, exceptions)
            b1, b2 = first.compute_bounds(win)[1], second.compute_bounds(win)[1]
            assert b1.get_x() < 40, b1.get_x()
            assert b2.get_x() > b1.get_x()
            assert abs(b1.get_y() - b2.get_y()) < 2
            assert abs(first.get_height() - second.get_height()) < 2

            # A long Revo line must not widen the card, and so cannot widen the window.
            width_before = first.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
            first.set_revo("17:18:19  INFO: " + "a very long Revo line " * 10)
            assert first.measure(Gtk.Orientation.HORIZONTAL, -1)[1] == width_before

            # A real click on the preview opens the menu.
            card = win._cards["rt1"]
            _click(card.menu_button, exceptions)
            _pump_until(lambda: card.popover.get_mapped(), exceptions)
            popover = card.popover
            labels = [w.get_label() for w in _widgets(popover.get_child())
                      if isinstance(w, Gtk.Label) and w.get_label()]
            assert labels == ["Disable preview", "Show window", "Start session", "Stop session",
                              "Restart session", "Refresh preview", "More…"], labels
            _click(_button(popover, label="Disable preview"), exceptions)
            _pump_until(lambda: "rt1" in win._preview_off, exceptions)
            _click(card.stats["Memory"], exceptions)
            _pump_until(lambda: card.popover.get_mapped(), exceptions)
            _click(_button(card.popover, label="Enable preview"), exceptions)
            _pump_until(lambda: "rt1" not in win._preview_off, exceptions)
            _click(card.menu_button, exceptions)
            _pump_until(lambda: card.popover.get_mapped(), exceptions)
            _click(_button(card.popover, label="More…"), exceptions)
            _pump_until(lambda: isinstance(win.dialog, gui.SessionSettings)
                        and win.dialog.d.get_mapped(), exceptions)
            _click(_button(win.dialog.d, label="Done"), exceptions)
            _pump_until(lambda: not win.dialog.d.get_mapped(), exceptions)

            # A resize must reflow already-rendered cards, not just future rebuilds.
            card_width = card.get_width()
            for width, columns in ((760, 2), (1600, 4), (990, 2)):
                subprocess.run(["xdotool", "windowsize", str(xid), str(width), "730"],
                               check=True, timeout=5, capture_output=True)
                try:
                    _pump_until(lambda: abs(win.get_width() - width) <= 48 and win._columns >= columns
                                and (width > 1000 or win._columns == columns), exceptions)
                except AssertionError:
                    raise AssertionError(f"resize {width}: window={win.get_width()}, "
                                         f"viewport={win.scroll.get_width()}, columns={win._columns}")
                assert card.get_width() == card_width, (width, card.get_width(), card_width)

            # Start the stopped card from its button, then the window controls.
            class Viewer:
                def __init__(self):
                    self.closed = False

                def poll(self):
                    return 0 if self.closed else None

                def terminate(self):
                    self.closed = True

            mocks.enter_context(patch.object(win, "_open_and_watch",
                                             side_effect=lambda s: win._viewers.__setitem__(s["username"], Viewer())))
            win._prev["rt3"] = False
            win._cards["rt3"].power.emit("clicked")
            _pump_until(lambda: started.called and not win.busy and not win._refreshing, exceptions)
            _pump_until(lambda: win._sessions["rt3"]["running"] and win._is_viewer_open("rt3"), exceptions)
            win._cards["rt3"].desktop.emit("clicked")
            _pump_until(lambda: not win._is_viewer_open("rt3") and not win._refreshing, exceptions)
            win.on_toggle_viewer(dict(sessions[2]))
            _pump_until(lambda: win._is_viewer_open("rt3") and not win._refreshing, exceptions)
            _click(win.hide_all_btn, exceptions)
            _pump_until(lambda: not win._is_viewer_open("rt3") and not win._is_viewer_open("rt1")
                        and not win._refreshing, exceptions)
            _click(win.show_all_btn, exceptions)
            _pump_until(lambda: win._is_viewer_open("rt3") and not win._refreshing, exceptions)
            win.on_restart(dict(sessions[2]))
            _pump_until(lambda: not win.busy and not win._refreshing, exceptions)
            win.on_stop(dict(sessions[2]))
            _pump_until(lambda: not win.busy and not win._refreshing, exceptions)
            assert not sessions[2]["running"]

            # Real frames, periodic refresh, stale/error handling, stopped skip.
            frame = preview.Frame(1366, 768, b"\x30\x80\xc0\0" * (1366 * 768))
            grab = mocks.enter_context(patch.object(preview, "grab", return_value=frame))
            win.refresh(force=True)
            _pump_until(lambda: not win._refreshing, exceptions)
            win.refresh_previews()
            _pump_until(lambda: not win._preview_pending
                        and win._previews["rt1"][1].get_texture() is not None, exceptions)
            primary = lambda: sum(c.args[0] == client.sock_path("rt1") for c in grab.call_args_list)
            initial = primary()
            _pump_until(lambda: primary() >= initial + 2, exceptions)
            texture = win._previews["rt1"][1].get_texture()
            win.preview_done("rt1", win._preview_generation - 1, frame)
            assert win._previews["rt1"][1].get_texture() is texture
            grab.side_effect = OSError("test connection failure")
            win._previews["rt1"][1].set_texture(None)
            win.refresh_previews()
            _pump_until(lambda: win._idle_hints["rt1"].get_label().startswith("Preview unavailable"), exceptions)
            assert "test connection failure" in win._preview_buttons["rt1"].get_tooltip_text()
            grab.side_effect = None
            sessions[0]["running"] = False
            win.refresh(force=True)
            _pump_until(lambda: not win._refreshing and not win._sessions["rt1"]["running"]
                        and not win._preview_pending, exceptions)
            count = primary()
            win.refresh_previews()
            assert primary() == count, "stopped sessions must not be captured"

            refresh_source, preview_source = win._refresh_source, win._preview_source
            win.on_close()
            context = GLib.MainContext.default()
            for _ in range(50):
                while context.pending():
                    context.iteration(False)
                time.sleep(0.005)
            assert win._closed
            assert GLib.MainContext.default().find_source_by_id(refresh_source) is None
            assert GLib.MainContext.default().find_source_by_id(preview_source) is None
            win.destroy()
            assert not exceptions
            print("GUI checks passed: cards, real menu clicks, actions, previews")
        finally:
            app.quit()


def dialogs_child():
    global _Gdk, _GdkX11, _Gtk, _GLib
    (Gdk, GdkX11, Gio, GLib, Gtk, camera, client, gui, portals, preview,
     settings, webhook, exceptions) = _setup()
    _Gdk, _GdkX11, _Gtk, _GLib = Gdk, GdkX11, Gtk, GLib
    sessions = []

    def create(name, user, password, desktop="mate"):
        sessions.append(dict(name=name, username=user, desktop=desktop, geometry="1280x800", running=False))
    created = Mock(side_effect=create)
    with ExitStack() as mocks:
        _patches(sessions, mocks, client, camera, webhook, portals, preview, gui)
        mocks.enter_context(patch.object(client, "create", created))
        app = gui.App()
        app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        app.activate()
        try:
            win = app.win
            _pump_until(lambda: app._changelog_dialog.get_mapped(), exceptions)
            _click(_button(app._changelog_dialog, label="Got it"), exceptions)
            _pump_until(lambda: not app._changelog_dialog.get_mapped(), exceptions)
            _pump_until(lambda: win.get_mapped() and not win._refreshing, exceptions)

            state = settings.load()
            state["defaults"] = {"gpu": "off", "autostart": {
                "cordial": {"enabled": True, "delay": 9},
                "revo": {"enabled": False, "delay": 45}}}
            settings.save(state)
            _click(_button(win, label="New session"), exceptions)
            _pump_until(lambda: isinstance(win.dialog, gui.CreateDialog), exceptions)
            dialog = win.dialog
            dialog.name.set_text("GUI test")
            dialog.user.set_text("rt1")
            dialog.pw.set_text("ab")
            dialog.pw2.set_text("ab")
            _click(dialog.go, exceptions)
            _pump_until(lambda: "8-128" in dialog.err.get_label(), exceptions)
            created.assert_not_called()
            dialog.d.close()
            _pump_until(lambda: not dialog.d.get_mapped(), exceptions)

            state = settings.load()
            state["allow_short_passwords"] = True
            settings.save(state)
            _click(_button(win, label="New session"), exceptions)
            _pump_until(lambda: win.dialog is not dialog and win.dialog.d.get_mapped(), exceptions)
            dialog = win.dialog
            dialog.name.set_text("GUI test")
            dialog.user.set_text("rt1")
            dialog.pw.set_text("ab")
            dialog.pw2.set_text("ab")
            dialog.desk.set_selected(1)
            _click(dialog.go, exceptions)
            _pump_until(lambda: sessions and len(win._cards) == 1, exceptions)
            created.assert_called_once_with("GUI test", "rt1", "ab", desktop="xfce")
            assert client.gpu_mode("rt1") == "off"
            assert client.autostart_config("rt1")["cordial"] == {
                "enabled": True, "command": client.autostart_config("rt1")["cordial"]["command"],
                "delay": 9}

            _click(_button(win._cards["rt1"], tooltip="Session settings"), exceptions)
            _pump_until(lambda: isinstance(win.dialog, gui.SessionSettings), exceptions)
            session_dialog = win.dialog
            assert set(session_dialog.auto_rows) == {"cordial", "revo"}
            assert any(isinstance(w, gui.Adw.ActionRow)
                       and w.get_title() == "Screen size (on start)"
                       and w.get_subtitle() == "1280x800" for w in _widgets(session_dialog.d))
            assert session_dialog.gpu_row.get_selected() == 0  # defaults said Software
            session_dialog.clip.set_active(True)
            switch, wait = session_dialog.auto_rows["cordial"]
            switch.set_active(False)
            assert not wait.get_sensitive()
            switch.set_active(True)
            assert wait.get_sensitive()
            wait.set_value(7)
            session_dialog.gpu_row.set_selected(0)
            assert client.clipboard_enabled("rt1")
            assert client.autostart_config("rt1")["cordial"]["delay"] == 7
            assert client.gpu_mode("rt1") == "off"
            _click(_button(session_dialog.d, label="Done"), exceptions)
            _pump_until(lambda: not session_dialog.d.get_mapped(), exceptions)

            _click(_button(win, label="Settings"), exceptions)
            _pump_until(lambda: isinstance(win.dialog, gui.SettingsDialog), exceptions)
            preferences = win.dialog
            assert set(preferences.pages) == {"Info", "Appearance", "Startup & recovery",
                                              "Roblox defaults", "Drivers & graphics",
                                              "Webhook", "Contact me", "License", "Credits", "Other"}
            assert preferences.logs.get_active() and not preferences.auto_restart.get_active() and not preferences.anon.get_active()
            preferences.auto_restart.set_active(True)
            assert settings.load()["auto_restart"]
            assert settings.load()["theme"] == "mono"
            assert preferences.default_cordial.get_active()
            assert preferences.default_cordial_wait.get_value() == 9
            preferences.default_cordial.set_active(False)
            assert not settings.load()["defaults"]["autostart"]["cordial"]["enabled"]
            preferences.default_gpu_row.set_selected(0)
            assert settings.load()["defaults"]["gpu"] == "off"
            preferences.theme_category.set_selected(0)
            preferences.theme_choice.set_selected(1)
            assert settings.load()["theme"] == "white"
            preferences.sidebar.select_row(preferences.sidebar.get_row_at_index(
                list(preferences.pages).index("License")))
            assert any(isinstance(w, Gtk.LinkButton) and "polyformproject.org" in w.get_uri()
                       for w in _widgets(preferences.pages["License"]))
            preferences.sidebar.select_row(preferences.sidebar.get_row_at_index(
                list(preferences.pages).index("Webhook")))
            hook = preferences.webhook
            assert not hook.enabled.get_active()
            for row in (hook.url, hook.user_id, hook.usage, hook.errors):
                assert not row.is_sensitive(), "disabled webhook controls must be greyed out"
            hook.enabled.set_active(True)
            assert hook.url.get_sensitive()
            assert not hook.usage_options.get_visible()
            hook.usage.set_active(True)
            assert hook.usage_options.get_visible()
            hook.interval.set_selected(3)
            assert hook.custom.get_visible()
            hook.custom.set_value(7)
            hook.aligned.set_active(True)
            hook.errors.set_active(True)
            hook.ping_errors.set_active(True)
            hook.user_id.set_text("123456789012345679")
            hook.url.set_text("http://invalid.test/webhook")
            hook.save()
            assert hook.err.get_visible() and hook.err.get_label()
            assert not settings.load()["webhook"]["enabled"]
            url = "https://discord.com/api/webhooks/123456789012345678/" + "a" * 60
            hook.url.set_text(url)
            hook.save()
            assert not hook.err.get_visible()
            saved = settings.load()["webhook"]
            assert saved["enabled"] and saved["url"] == url
            assert saved["usage_enabled"] and saved["errors_enabled"] and saved["ping_errors"]
            assert saved["interval_minutes"] == 7 and saved["align_clock"]
            _click(_button(preferences.d, label="Done"), exceptions)
            _pump_until(lambda: not preferences.d.get_mapped(), exceptions)

            preferences.sidebar.select_row(preferences.sidebar.get_row_at_index(
                list(preferences.pages).index("Credits")))
            rows = [(w.get_title(), w.get_subtitle()) for w in _widgets(preferences.pages["Credits"])
                    if isinstance(w, gui.Adw.ActionRow)]
            assert ("ataddyjourney", "Development Help") in rows

            accepted = Mock()
            confirmation = gui.confirm(win, "Delete?", "Test only", "Delete", accepted)
            assert confirmation.get_default_response() == "cancel"
            confirmation.emit("response", "cancel")
            accepted.assert_not_called()
            confirmation = gui.confirm(win, "Delete?", "Test only", "Delete", accepted)
            confirmation.emit("response", "go")
            accepted.assert_called_once()
            assert not exceptions
            print("GUI checks passed: dialogs, settings, webhook, license")
        finally:
            app.quit()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--child"] and sys.argv[2:3] == ["main"]:
        main_child()
    elif sys.argv[1:2] == ["--child"] and sys.argv[2:3] == ["dialogs"]:
        dialogs_child()
    else:
        unittest.main()
