"""Profile picker for the shared Cordial-as-Sober launcher."""
import os
import shutil
import subprocess
import sys
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from . import client  # noqa: E402

APP_ID = "org.rerdp.CordialProfiles"


def rerdp_command(*args):
    from . import paths
    exe = paths.BIN if os.path.exists(paths.BIN) else None
    return ([exe] if exe else [sys.executable, "-m", "rerdp"]) + list(args)


class ProfileDialog:
    def __init__(self, win, title, name=None, username="", on_save=None):
        self.win, self.on_save = win, on_save
        self.d = Adw.Dialog(title=title, content_width=420)
        view = Adw.ToolbarView()
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.d.close())
        save = Gtk.Button(label="Save")
        save.add_css_class("suggested-action")
        save.connect("clicked", self.save)
        header.pack_start(cancel)
        header.pack_end(save)
        view.add_top_bar(header)
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(
            title="Profile",
            description="A separate Cordial profile has its own Roblox login and settings.")
        self.name = Adw.EntryRow(title="Profile name")
        self.username = Adw.EntryRow(title="Roblox username (optional)")
        if name:
            self.name.set_text(name)
            self.name.set_editable(False)
        self.username.set_text(username)
        group.add(self.name)
        group.add(self.username)
        page.add(group)
        self.err = Gtk.Label(wrap=True, xalign=0, margin_start=18, margin_end=18)
        self.err.add_css_class("error")
        self.err.set_visible(False)
        errors = Adw.PreferencesGroup()
        errors.add(self.err)
        page.add(errors)
        view.set_content(page)
        self.d.set_child(view)

    def present(self):
        self.d.present(self.win)

    def save(self, *_):
        name, username = self.name.get_text().strip(), self.username.get_text().strip()
        if not name:
            self.show_error("Enter a profile name.")
            return
        self.err.set_visible(False)
        self.win.busy(True, "Saving…")

        def work():
            try:
                if self.on_save is None or self.on_save == "label":
                    client.profile_label(name, username)
                else:
                    client.profile_create(name, username)
                error = ""
            except Exception as e:
                error = str(e)
            GLib.idle_add(self.done, self.d, error)

        threading.Thread(target=work, daemon=True).start()

    def show_error(self, text):
        self.err.set_visible(True)
        self.err.set_label(text)

    def done(self, _d, error):
        self.win.busy(False)
        if error:
            self.show_error(error)
            return False
        self.d.close()
        self.win.reload()
        return False


class ProfileWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="ReRDP Cordial", default_width=640, default_height=560)
        self.rows = {}
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title="ReRDP Cordial",
                                                subtitle="Shared Roblox profiles for your desktop sessions"))
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh")
        refresh.connect("clicked", lambda *_: self.reload())
        header.pack_end(refresh)
        view.add_top_bar(header)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                          margin_start=16, margin_end=16, margin_top=8, margin_bottom=16)
        self.status = Gtk.Label(xalign=0, wrap=True)
        self.status.add_css_class("dim-label")
        self.status.set_text("Loading profiles…")
        content.append(self.status)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE,
                                vexpand=True, show_separators=True)
        self.list.add_css_class("boxed-list")
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(self.list)
        content.append(scroll)
        buttons = Gtk.Box(spacing=8)
        self.create_btn = Gtk.Button(label="Create profile")
        self.create_btn.connect("clicked", self.create)
        self.edit_btn = Gtk.Button(label="Edit username")
        self.edit_btn.connect("clicked", self.edit)
        self.delete_btn = Gtk.Button(label="Delete profile…")
        self.delete_btn.add_css_class("destructive-action")
        self.delete_btn.set_sensitive(False)
        self.delete_btn.connect("clicked", self.delete)
        self.download_btn = Gtk.Button(label="Download build…", tooltip_text="Open Cordial to download the Roblox build")
        self.download_btn.set_sensitive(False)
        self.download_btn.connect("clicked", self.download)
        self.launch_btn = Gtk.Button(label="Launch")
        self.launch_btn.add_css_class("suggested-action")
        self.launch_btn.set_sensitive(False)
        self.launch_btn.connect("clicked", self.launch)
        buttons.append(self.create_btn)
        buttons.append(self.edit_btn)
        buttons.append(self.delete_btn)
        buttons.append(self.download_btn)
        buttons.append(Gtk.Box(hexpand=True))
        buttons.append(self.launch_btn)
        content.append(buttons)
        view.set_content(content)
        self.toasts = Adw.ToastOverlay()
        self.toasts.set_child(view)
        self.set_content(self.toasts)
        self.list.connect("row-selected", lambda *_: self.update_buttons())
        self.connect("notify::is-active", lambda *_: self.is_active() and self.reload())
        self.reload()

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast.new(text))

    def busy(self, on, text=""):
        for button in (self.create_btn, self.edit_btn, self.delete_btn, self.download_btn, self.launch_btn, self.list):
            button.set_sensitive(not on)
        if on:
            self.status.set_text(text or "Working…")
            self.launch_btn.set_sensitive(False)
        else:
            self.update_buttons()

    def selected(self):
        row = self.list.get_selected_row()
        return self.rows.get(row) if row else None

    def update_buttons(self):
        profile = self.selected()
        self.edit_btn.set_sensitive(bool(profile))
        self.delete_btn.set_sensitive(bool(profile and not profile.get("busy")))
        self.download_btn.set_sensitive(bool(profile and not profile.get("busy")))
        self.launch_btn.set_sensitive(bool(profile and not profile.get("busy")))

    def reload(self):
        self.status.set_text("Loading profiles…")
        self.busy(True, "Loading profiles…")
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self):
        try:
            client.profile_import()
            catalog = client.profile_catalog()
        except Exception as e:
            GLib.idle_add(self.loaded, None, str(e))
            return
        GLib.idle_add(self.loaded, catalog, "")

    def loaded(self, catalog, error):
        self.busy(False)
        if error:
            self.status.set_text(f"Could not load profiles: {error}")
            return False
        self.status.set_text("Pick a profile, then Launch. It opens Cordial only; start Revo yourself.")
        self.list.remove_all()
        self.rows = {}
        for profile in catalog["profiles"]:
            row = Adw.ActionRow(title=profile["title"])
            row.set_subtitle("In use by " + profile["busy_session"] if profile.get("busy")
                             else "Available")
            self.list.append(row)
            self.rows[row] = profile
        if not catalog["profiles"]:
            self.status.set_text("No profiles yet. Create one, or import happens automatically "
                                 "when Cordial has existing profiles on this computer.")
        self.update_buttons()
        return False

    def create(self, *_):
        ProfileDialog(self, "Create Cordial profile", on_save="create").present()

    def edit(self, *_):
        profile = self.selected()
        if profile:
            ProfileDialog(self, "Roblox username", name=profile["name"],
                          username=profile["username"], on_save="label").present()

    def delete(self, *_):
        profile = self.selected()
        if not profile:
            return
        d = Adw.AlertDialog.new(f"Delete profile \u201c{profile['name']}\u201d?",
                                "Its Roblox login, settings and local data are removed permanently.")
        d.add_response("cancel", "Cancel")
        d.add_response("delete", "Delete")
        d.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)

        def done(_d, response):
            if response != "delete":
                return
            self.busy(True, "Deleting…")

            def work():
                try:
                    client.profile_delete(profile["name"])
                    error = ""
                except Exception as e:
                    error = str(e)
                GLib.idle_add(self.deleted, error)

            threading.Thread(target=work, daemon=True).start()

        d.connect("response", done)
        d.present(self)

    def deleted(self, error):
        self.busy(False)
        self.toast(f"Could not delete the profile: {error}" if error else "Profile deleted.")
        self.reload()
        return False

    def download(self, *_):
        profile = self.selected()
        if not profile:
            return
        try:
            subprocess.Popen(rerdp_command("cordial-launch", "--profile", profile["name"], "--download"),
                             start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            self.toast(f"Could not start Cordial: {e}")
            return
        self.toast(f"Opening Cordial to download the Roblox build for “{profile['name']}”…")
        GLib.timeout_add(250, lambda: self.get_application().quit() or False)

    def launch(self, *_):
        profile = self.selected()
        if not profile:
            return
        try:
            subprocess.Popen(rerdp_command("cordial-launch", "--profile", profile["name"]),
                             start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            self.toast(f"Could not start Cordial: {e}")
            return
        self.toast(f"Opening Cordial with profile “{profile['name']}”…")
        GLib.timeout_add(250, lambda: self.get_application().quit() or False)


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)
        self.win = None

    def do_activate(self):
        if self.win is None:
            self.win = ProfileWindow(self)
        self.win.present()


def run():
    return App().run(None)
