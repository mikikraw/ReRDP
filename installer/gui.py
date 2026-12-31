#!/usr/bin/env python3
"""ReRDP graphical installer, started by install.sh in a graphical session."""
import argparse
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, HERE)
import gui_plan  # noqa: E402

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Adw, Gdk, GLib, Gtk
except (ImportError, ValueError) as exc:
    Adw = Gdk = GLib = Gtk = None
    _GTK_ERROR = exc
else:
    _GTK_ERROR = None

EXTRA_CSS = """
.installer-title { font-size: 22px; font-weight: 800; letter-spacing: -0.2px; }
.installer-sub { font-size: 13px; opacity: 0.65; }
.installer-card { background-color: rgba(255,255,255,0.045); border: 1px solid rgba(255,255,255,0.10);
  border-radius: 12px; padding: 16px; }
.installer-options > box {
  background-color: rgba(255,255,255,0.035);
  background-image: linear-gradient(145deg, rgba(255,255,255,0.045), rgba(255,255,255,0.015));
  border: 1px solid rgba(255,255,255,0.09);
  border-radius: 16px;
  box-shadow: 0 3px 10px rgba(0,0,0,0.14);
  padding: 2px;
}
.installer-summary { font-size: 14px; }
.installer-summary-title { font-size: 12px; font-weight: 700; opacity: 0.72; }
.installer-error { color: #ff7b7b; }
"""


class InstallerWindow(Adw.ApplicationWindow):
    def __init__(self, app, dry_run=False):
        super().__init__(application=app)
        self.set_title("ReRDP Installer")
        self.set_default_size(640, 600)
        self.add_css_class("rerdp-window")
        self.dry_run = dry_run
        self.state = self._inspect()
        self.action = "install"
        self.working = False
        self.finished = False
        self.plan = None

        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title="ReRDP Installer",
                                                subtitle="v" + gui_plan.VERSION))
        view.add_top_bar(header)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.stack = Gtk.Stack()
        self.stack.set_vexpand(True)
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(180)
        content.append(self.stack)
        footer = Gtk.Box(spacing=8, margin_start=20, margin_end=20, margin_top=12, margin_bottom=18)
        self.back_btn = Gtk.Button(label="Back")
        self.back_btn.connect("clicked", lambda *_: self.go_back())
        footer.append(self.back_btn)
        footer.append(Gtk.Box(hexpand=True))
        self.next_btn = Gtk.Button(label="Next")
        self.next_btn.add_css_class("suggested-action")
        self.next_btn.connect("clicked", lambda *_: self.go_next())
        footer.append(self.next_btn)
        content.append(footer)
        view.set_content(content)
        self.set_content(view)

        self.pages = {}
        self._build_action_page()
        self._build_desktop_page()
        self._build_tiger_page()
        self._build_summary_page()
        self._build_progress_page()
        self.show_page("action")

    def _inspect(self):
        state = gui_plan.inspect_system()
        if self.dry_run:
            state["current"] = None
            state["installed_desktops"] = {key: False for key in state["installed_desktops"]}
        return state

    def _page(self, name):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                      margin_start=20, margin_end=20, margin_top=18, margin_bottom=8)
        title = Gtk.Label(xalign=0)
        title.add_css_class("installer-title")
        box.append(title)
        self.pages[name] = {"box": box, "title": title}
        self.stack.add_named(box, name)
        return box

    def _radio_row(self, box, group, title, subtitle, active=False):
        row = Adw.ActionRow(title=title, subtitle=subtitle)
        check = Gtk.CheckButton()
        if group is not None:
            check.set_group(group)
        check.set_active(active)
        row.add_suffix(check)
        row.set_activatable_widget(check)
        box.add(row)
        return row, check

    def _build_action_page(self):
        box = self._page("action")
        self.pages["action"]["title"].set_label("What do you want to do?")
        group = Adw.PreferencesGroup()
        group.add_css_class("installer-options")
        current = self.state.get("current")
        if not current:
            options = [("install", "Install ReRDP", f"Install ReRDP {gui_plan.VERSION}.")]
        elif current != gui_plan.VERSION:
            options = [
                ("install", "Update ReRDP", f"Update {current} to {gui_plan.VERSION}; sessions and settings stay."),
                ("reinstall", "Reinstall ReRDP", "Replace the installed files; sessions, accounts and settings stay."),
                ("uninstall", "Uninstall ReRDP", "Remove the application only; sessions and accounts stay."),
            ]
        else:
            options = [
                ("reinstall", "Reinstall ReRDP", f"ReRDP {gui_plan.VERSION} is already installed; replace the application files."),
                ("uninstall", "Uninstall ReRDP", "Remove the application only; sessions and accounts stay."),
            ]
        self.action = options[0][0]
        self.action_checks = {}
        self.action_rows = {}
        first = None
        for name, label, detail in options:
            row, check = self._radio_row(group, first, label, detail, first is None)
            first = first or check
            self.action_checks[name] = check
            self.action_rows[name] = row
            check.connect("toggled", lambda c, n=name: self.set_action(n) if c.get_active() else None)
        box.append(group)

    def _build_desktop_page(self):
        box = self._page("desktops")
        self.pages["desktops"]["title"].set_label("Select your desktops")
        group = Adw.PreferencesGroup(description="Choose the desktops ReRDP sessions can use.")
        group.add_css_class("installer-options")
        self.desktop_checks = {}
        installed = self.state.get("installed_desktops", {})
        rows = [
            ("mate", "MATE", "Recommended", True),
            ("xfce", "Xfce", "Light", True),
            ("cinnamon", "Cinnamon (Linux Mint)", "For non-advanced Linux users", True),
            ("lxqt", "LXQt", "Very very light", True),
        ]
        for key, title, subtitle, supported in rows:
            row = Adw.ActionRow(title=title, subtitle=subtitle)
            check = Gtk.CheckButton()
            check.set_active(bool(installed.get(key)) if supported else False)
            check.set_sensitive(supported or self.dry_run)
            row.set_sensitive(supported or self.dry_run)
            row.add_suffix(check)
            row.set_activatable_widget(check)
            group.add(row)
            self.desktop_checks[key] = check
        if not any(self.desktop_checks[k].get_active() for k in self.desktop_checks):
            self.desktop_checks["mate"].set_active(True)
        box.append(group)

    def _build_tiger_page(self):
        box = self._page("tiger")
        self.pages["tiger"]["title"].set_label("Select your TigerVNC build")
        group = Adw.PreferencesGroup()
        group.add_css_class("installer-options")
        self.tiger_checks = {}
        _row, first = self._radio_row(
            group, None, "Custom (Recommended)",
            "Includes ReRDP camera fixes; falls back automatically if a system update breaks it.", True)
        self.tiger_checks["patched"] = first
        _row, second = self._radio_row(
            group, first, "Unmodified",
            "Official TigerVNC build; does not include the ReRDP camera fix.")
        self.tiger_checks["official"] = second
        box.append(group)

    def _build_summary_page(self):
        box = self._page("summary")
        self.pages["summary"]["title"].set_label("Summary")
        self.summary_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.summary_card.add_css_class("installer-card")
        box.append(self.summary_card)

    def _build_progress_page(self):
        box = self._page("progress")
        self.progress_title = self.pages["progress"]["title"]
        self.progress = Gtk.ProgressBar()
        self.progress.set_show_text(False)
        self.progress_label = Gtk.Label(xalign=0)
        self.progress_label.add_css_class("installer-sub")
        box.append(self.progress)
        box.append(self.progress_label)

    def set_action(self, name):
        self.action = name

    def selected_desktops(self):
        return [key for key, check in self.desktop_checks.items()
                if check.get_sensitive() and check.get_active()]

    def selected_patched(self):
        return self.tiger_checks["patched"].get_active()

    def show_page(self, name):
        self.stack.set_visible_child_name(name)
        self.current_page = name
        back = name in ("desktops", "tiger", "summary")
        self.back_btn.set_visible(back and not self.working)
        if name == "action":
            self.next_btn.set_label("Next")
            self.next_btn.set_sensitive(True)
        elif name == "desktops":
            self.next_btn.set_label("Next")
            self.next_btn.set_sensitive(bool(self.selected_desktops()))
        elif name == "tiger":
            self.next_btn.set_label("Next")
            self.next_btn.set_sensitive(True)
        elif name == "summary":
            self.next_btn.set_label("Uninstall" if self.action == "uninstall" else "Install")
            self.next_btn.set_sensitive(True)
        elif name == "progress":
            self.next_btn.set_visible(self.finished)
            self.next_btn.set_sensitive(self.finished)

    def refresh_summary(self):
        state = self._inspect()
        self.state = state
        self.plan = gui_plan.build_plan(self.action, self.selected_desktops(),
                                        self.selected_patched(), state,
                                        preview=self.dry_run)
        while (child := self.summary_card.get_first_child()) is not None:
            self.summary_card.remove(child)
        for title, detail in gui_plan.summary_rows(self.plan):
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            heading = Gtk.Label(label=title, xalign=0)
            heading.add_css_class("installer-summary-title")
            value = Gtk.Label(label=detail, xalign=0, wrap=True)
            value.add_css_class("installer-sub")
            value.set_selectable(True)
            row.append(heading)
            row.append(value)
            self.summary_card.append(row)
        self.next_btn.set_sensitive(not self.plan.get("errors"))

    def go_back(self):
        if self.working:
            return
        if self.current_page == "desktops":
            self.show_page("action")
        elif self.current_page == "tiger":
            self.show_page("desktops")
        elif self.current_page == "summary":
            self.show_page("action" if self.action == "uninstall" else "tiger")

    def go_next(self):
        if self.working:
            return
        if self.current_page == "action":
            self.show_page("summary" if self.action == "uninstall" else "desktops")
        elif self.current_page == "desktops":
            if not self.selected_desktops():
                return
            self.show_page("tiger")
        elif self.current_page == "tiger":
            self.refresh_summary()
            self.show_page("summary")
        elif self.current_page == "summary":
            if self.action == "uninstall":
                self.confirm_uninstall()
            else:
                self.start_work()
        elif self.current_page == "progress" and self.finished:
            self.close()

    def confirm_uninstall(self):
        dialog = Adw.AlertDialog.new("Uninstall ReRDP?",
                                     "This removes the application files only. Sessions, accounts and settings stay.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("uninstall", "Uninstall")
        dialog.set_response_appearance("uninstall", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", lambda _d, response: self.start_work()
                       if response == "uninstall" else None)
        dialog.present(self)

    def start_work(self):
        if self.action == "uninstall":
            self.progress_title.set_label("Removing ReRDP")
        else:
            self.progress_title.set_label("Installing ReRDP " + gui_plan.VERSION)
        self.progress.set_fraction(0.0)
        self.progress_label.remove_css_class("installer-error")
        self.progress_label.set_label("Please wait")
        self.working = True
        self.finished = False
        self.show_page("progress")
        self.next_btn.set_visible(False)
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        try:
            if self.dry_run:
                steps = self.plan["steps"]
                for index, step in enumerate(steps):
                    label = step[2] if step[0] == "pkg" else step[1]
                    GLib.idle_add(self._progress, index + 1, len(steps), "Dry run: " + label)
                    time.sleep(0.45)
                GLib.idle_add(self._done, None)
                return
            gui_plan.run_plan(self.plan, progress=lambda i, n, label: GLib.idle_add(
                self._progress, i, n, label))
            GLib.idle_add(self._done, None)
        except gui_plan.RebootRequired as exc:
            GLib.idle_add(self._done, str(exc), True)
        except Exception as exc:
            GLib.idle_add(self._done, exc)

    def _progress(self, index, total, label):
        self.progress.set_fraction(0.0 if not total else max(0.05, min(1.0, index / total)))
        self.progress_label.set_label(label)
        return False

    def _done(self, error, reboot_required=False):
        self.working = False
        self.finished = True
        self.back_btn.set_visible(False)
        self.next_btn.set_visible(True)
        self.next_btn.set_sensitive(True)
        self.next_btn.set_label("Close")
        if error:
            if reboot_required:
                self.progress_title.set_label("Reboot required")
                self.progress_label.set_label(str(error))
            else:
                self.progress_title.set_label("Installation failed")
                self.progress_label.add_css_class("installer-error")
                self.progress_label.set_label(str(error))
        else:
            self.progress.set_fraction(1.0)
            if self.dry_run:
                self.progress_title.set_label("Dry run finished")
                self.progress_label.set_label("Dry run complete. Nothing was changed.")
            else:
                self.progress_label.set_label("ReRDP was removed." if self.action == "uninstall"
                                              else "ReRDP " + gui_plan.VERSION + " is installed.")
        return False


class InstallerApp(Adw.Application):
    def __init__(self, dry_run=False):
        super().__init__(application_id="org.rerdp.Installer")
        self.dry_run = dry_run

    def do_activate(self):
        provider = Gtk.CssProvider()
        try:
            from rerdp.gui import theme_css
            css = theme_css("mono").decode()
        except Exception:
            css = ""
        provider.load_from_data((css + EXTRA_CSS).encode())
        display = Gdk.Display.get_default()
        if display:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.win = InstallerWindow(self, dry_run=self.dry_run)
        self.win.present()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="rerdp-installer-gui")
    parser.add_argument("--plan", action="store_true", help="print the planned install and exit")
    parser.add_argument("--dry-run", action="store_true",
                        help="preview the installer with no ReRDP installed; changes nothing")
    args = parser.parse_args(argv)
    if args.plan:
        state = gui_plan.inspect_system()
        plan = gui_plan.build_plan("install", ["mate"], True, state)
        print("\n".join(gui_plan.summary_lines(plan)))
        return 0
    if _GTK_ERROR is not None:
        print("GTK 4 and libadwaita are required: " + str(_GTK_ERROR), file=sys.stderr)
        return 1
    if (os.geteuid() != 0 and not args.dry_run
            and os.environ.get("RERDP_INSTALLER_SUDO") != "1"):
        print("Run ./install.sh from the extracted release folder to start the graphical installer.",
              file=sys.stderr)
        return 1
    app = InstallerApp(dry_run=args.dry_run)
    return app.run(argv or [])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
