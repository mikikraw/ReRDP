"""ReRDP window: GTK4 with libadwaita, built for a calm, detailed layout."""
import datetime
import os
import re
import subprocess
import sys
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Graphene", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Graphene, Gtk, Pango

from . import __release_name__, __version__, __display_version__, client, settings, webhook, portals, changelog, recovery, camera, cordial_profiles, requirements, preview, updates, diagnose, report, log_alias, tray, paths
from . import validate as V

APP_ID = "org.rerdp.ReRdp"
DISCORD_URL = "https://discord.gg/sMASSyDzZJ"
DISCORD_NOTICE_LAST_DAY = datetime.date(2027, 1, 5)

CSS = b"""
.page-title { font-size: 24px; font-weight: 800; letter-spacing: -0.2px; }
.usage-line { font-size: 0.86em; opacity: 0.62; }
.card-title { font-weight: 700; font-size: 1.02em; }
.card-status { font-size: 0.8em; font-weight: 700; }
.stat-key { font-size: 0.76em; opacity: 0.52; letter-spacing: 0.4px; }
.stat-value { font-size: 0.92em; font-weight: 600; }
.session-card { border-radius: 14px; padding: 14px; }
.session-card.drop-target { border-color: #6ea8ff; box-shadow: 0 0 0 2px #6ea8ff55; }
.preview-shell { border-radius: 10px; padding: 0; }
.status-running { color: #5fd39a; }
.status-stopped { color: #8a8f98; }
.status-busy { color: #e5bd68; }
.dim { opacity: 0.62; }
.error-text { color: #ef8a7a; }
.quick-row { min-height: 38px; border-radius: 8px; padding: 0 12px; }
.quick-list button { background-color: transparent; }
button.quick-row:hover { background-color: alpha(currentColor, 0.11); }
button.quick-row:active { background-color: alpha(currentColor, 0.18); }
.preview-idle { color: #dfe6ee; }
.quick-list { background-color: transparent; }
.quick-list row { border-radius: 8px; }
"""

THEMES = {
    "revolution": ("Revolution", "linear-gradient(110deg, #356faa, #528eb8)",
                    "linear-gradient(110deg, #4383bd, #64a0c9)",
                    "linear-gradient(135deg, #071b2f 0%, #0c3650 40%, #35243e 74%, #30353d 100%)",
                    "linear-gradient(110deg, #0c2b43 0%, #19334b 65%, #38303b 100%)"),
    "ocean": ("Ocean", "#087eaa", "#169fc9", "#07191d", "#0d252b"),
    "arctic": ("Arctic", "#3d9ee8", "#63baf5", "#101b29", "#172838"),
    "sky": ("Sky", "#2788e8", "#50a8f5", "#09182a", "#10243a"),
    "cobalt": ("Cobalt", "#315bea", "#567cf5", "#0e1429", "#171f3b"),
    "neon": ("Neon cyan", "#008da8", "#00b7c8", "#07191e", "#0b252c"),
    "ice": ("Ice blue", "#4d82d5", "#77a9ee", "#101a28", "#182638"),
    "royal": ("Royal blue", "#554de3", "#8179ff", "#13132a", "#201d3d"),
    "deepsea": ("Deep sea", "#1769a8", "#2789c7", "#071722", "#0d2532"),
    "glacier": ("Glacier", "#3c77ac", "#5a9bd2", "#0d1b23", "#152a34"),
    "pink": ("Pink", "#a64eae", "#c96bd0", "#21111d", "#301a2a"),
    "graphite": ("Titanium", "#626b75", "#818c98", "#171a1e", "#24282e"),
    "mono": ("Carbon", "#454950", "#656a72", "#101112", "#1c1d1f"),
    "gnome": ("GNOME", "none", "none", "none", "none"),
    "white": ("White", "none", "none", "none", "none"),
    "slate": ("Slate", "none", "none", "none", "none"),
}

SOLID_THEMES = {
    "gnome": {"accent": "#3584e4", "hover": "#4a94ed", "background": "#242424",
              "panel": "#303030", "foreground": "#f6f5f4"},
    "white": {"accent": "#3584e4", "hover": "#4a94ed", "background": "#f6f5f4",
              "panel": "#ffffff", "foreground": "#241f31"},
    "slate": {"accent": "#6ea8dc", "hover": "#86b9e6", "background": "#1b1f24",
              "panel": "#242a31", "foreground": "#e6edf3"},
}
BASIC_THEMES = ("gnome", "white", "slate")
GRADIENT_THEMES = tuple(key for key in THEMES if key not in BASIC_THEMES)


def _first_color(value, fallback):
    match = re.search(r"#[0-9a-fA-F]{6}", value or "")
    return match.group(0) if match else fallback


def theme_colors(key):
    solid = SOLID_THEMES.get(key)
    if solid:
        return solid
    _label, accent, hover, background, panel = THEMES.get(key, THEMES["revolution"])
    return {
        "accent": _first_color(accent, "#6ea8dc"),
        "hover": _first_color(hover, "#86b9e6"),
        "background": _first_color(background, "#1b1f24"),
        "panel": _first_color(panel, "#242a31"),
        "foreground": "#e6edf3",
    }


def theme_css(key):
    c = theme_colors(key)
    return (CSS.decode() + f"""
window.rerdp-window, window.rerdp-dialog, dialog.rerdp-dialog, .rerdp-dialog,
dialog.rerdp-dialog > box {{
  background-color: {c['background']}; color: {c['foreground']};
}}
toolbarview, headerbar, preferencespage, preferencespage > scrolledwindow,
preferencespage > scrolledwindow > viewport, preferencesgroup, list, listview,
row, .boxed-list, .boxed-list > row {{
  background-color: transparent;
}}
preferencespage, preferencespage > scrolledwindow, preferencespage > scrolledwindow > viewport,
toolbarview, window.dialog, window.background, .dialog, sheet {{ background-color: {c['background']}; }}
preferencesgroup > box, .boxed-list {{ background-color: transparent; }}
button {{ background-image: none; background-color: {c['panel']}; color: {c['foreground']}; }}
button.flat, button.session-preview, button.quick-row {{ background-color: transparent; }}
window, window.dialog, dialog, .rerdp-dialog, dialog > contents, window.dialog > contents,
.rerdp-dialog > contents, popover > contents, popover.background > contents {{
  background-color: {c['background']};
}}
headerbar {{ background-color: {c['background']}; }}
preferencesgroup > box label, listview label {{ color: {c['foreground']}; }}
headerbar {{ box-shadow: none; border-bottom: 1px solid alpha(currentColor, 0.08); }}
.session-card {{ background-color: {c['panel']}; border: 1px solid alpha(currentColor, 0.09); }}
.session-card:hover {{ border-color: alpha({c['accent']}, 0.75); }}
.session-card .card-title {{ color: {c['foreground']}; }}
.status-running {{ color: {'#1d7a52' if key == 'white' else '#5fd39a'}; }}
.session-card button {{ border-radius: 9px; }}
button.session-preview {{
  padding: 0; border: 0; border-radius: 10px; background-color: #0e1116;
}}
button.session-preview:hover {{ background-color: #141a22; }}
.preview-shell {{ background-color: #0e1116; border-radius: 10px; }}
list.session-grid, list.session-grid > row {{
  background-color: transparent; border: 0; padding: 0; box-shadow: none;
}}
list.session-grid > row {{ margin: 4px; }}
.settings-sidebar {{ background-color: transparent; }}
.settings-sidebar image, .sidebar-heart {{ color: {c['foreground']}; }}
.sidebar-heart {{ font-size: 15px; min-width: 16px; }}
.settings-sidebar row {{ padding: 9px 12px; border-radius: 8px; margin: 2px 8px; }}
.settings-sidebar row:selected {{ background-color: {c['accent']}; color: #ffffff; }}
.settings-sidebar row:selected image {{ color: #ffffff; }}
button.suggested-action {{ background-color: {c['accent']}; color: #ffffff; }}
button.suggested-action:hover {{ background-color: {c['hover']}; }}
button.destructive-action {{ background-color: #8f3735; color: #ffffff; }}
switch:checked {{ background-color: {c['accent']}; }}
check:checked, radio:checked {{ background-color: {c['accent']}; color: #ffffff; }}
popover > contents {{ background-color: {c['background']}; border: 1px solid alpha(currentColor, 0.12);
  border-radius: 12px; box-shadow: 0 10px 28px rgba(0, 0, 0, 0.28); }}
popover.quick-popover, popover.quick-popover > contents {{
  background-color: {c['panel']}; box-shadow: none;
}}
.quick-list {{ background-color: {c['panel']}; }}
popover listview, popover list {{ background-color: transparent; }}
entry, spinbutton {{ border-radius: 8px; }}
selection {{ background-color: alpha({c['accent']}, 0.55); }}
""").encode()


def run_async(fn, done):
    def worker():
        try:
            res, err = fn(), None
        except Exception as e:
            res, err = None, e
            if not isinstance(e, client.HelperFailed):
                webhook.notify_error(f"ReRDP operation failed: {e}")
        GLib.idle_add(done, res, err)
    threading.Thread(target=worker, daemon=True).start()


def alert(parent, heading, body, ok="OK"):
    d = Adw.AlertDialog.new(heading, body)
    d.add_response("ok", ok)
    d.present(parent)
    return d


def confirm(parent, heading, body, action, on_yes, destructive=True):
    d = Adw.AlertDialog.new(heading, body)
    d.add_response("cancel", "Cancel")
    d.add_response("go", action)
    d.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE if destructive else Adw.ResponseAppearance.SUGGESTED)
    d.set_default_response("cancel")
    d.connect("response", lambda _d, response: on_yes() if response == "go" else None)
    d.present(parent)
    return d


def hint(text):
    """Small help icon whose tooltip explains a setting."""
    image = Gtk.Image.new_from_icon_name("help-about-symbolic")
    image.set_tooltip_text(text)
    image.add_css_class("dim-label")
    return image


def form_dialog(title, width=520, height=-1):
    if height and height > 0:
        d = Adw.Dialog(title=title, content_width=width, content_height=height)
    else:
        d = Adw.Dialog(title=title, content_width=width)
    d.add_css_class("rerdp-dialog")
    view = Adw.ToolbarView()
    header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
    header.add_css_class("flat")
    view.add_top_bar(header)
    page = Adw.PreferencesPage()
    page.set_margin_bottom(16)
    view.set_content(page)
    d.set_child(view)
    return d, header, page


def show_guide(win):
    """First-run steps, reopenable from Settings."""
    dialog, header, page = form_dialog("Getting started", width=640)
    close = Gtk.Button(label="Done")
    close.add_css_class("suggested-action")
    close.connect("clicked", lambda *_: dialog.close())
    header.pack_end(close)
    steps = Adw.PreferencesGroup(
        title="Set up a session",
        description="Do these once per session account. Afterwards Revo and ReRDP Cordial just work.")
    for title, body in (
        ("1. Install the apps",
         "Install Cordial and Revolution Macro as Flatpaks. ReRDP asks for them if they are missing."),
        ("2. Create a session",
         "Use New session, then open it. Each session gets its own Linux account and desktop."),
        ("3. Run ReRDP Cordial once",
         "Open ReRDP Cordial inside the session, use Quick Sign-In, and press Download (the Download build "
         "button in ReRDP Cordial opens it for you). If Sober already downloaded one, ReRDP reuses it automatically."),
        ("4. Start ReRDP Revolution Macro",
         "Press F1 in Revo to join or launch. Revo reaches Cordial through ReRDP and sees its game window."),
        ("5. Optional: Sober instead",
         "In session settings -> Roblox, choose Sober as the client. Revo then starts Sober untouched; "
         "ReRDP does not manage Sober profiles."),
        ("6. Everyday use",
         "Clipboard sharing is on by default. Right-drag moves the camera in games without shift lock; "
         "shift-lock camera still needs a Cordial-side fix."),
    ):
        steps.add(Adw.ActionRow(title=title, subtitle=body))
    page.add(steps)
    dialog.present(win)


class CreateDialog:
    def __init__(self, win):
        self.win = win
        self.d, header, page = form_dialog("Create session")
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.d.close())
        self.go = Gtk.Button(label="Create")
        self.go.add_css_class("suggested-action")
        self.go.connect("clicked", self.submit)
        header.pack_start(cancel)
        header.pack_end(self.go)
        short = settings.load()["allow_short_passwords"]
        box = Adw.PreferencesGroup(
            title="New account",
            description="A separate Linux account with its own desktop, home folder and apps.")
        self.name = Adw.EntryRow(title="Session name")
        self.user = Adw.EntryRow(title="Username (lowercase, empty = generate)")
        self.user.connect("notify::text", self.on_username_changed)
        self.pw = Adw.PasswordEntryRow(title="Password" + ("" if short else " (8+ characters)"))
        self.pw2 = Adw.PasswordEntryRow(title="Repeat password")
        self.desk = Adw.ComboRow(title="Desktop", model=Gtk.StringList.new(
            ["MATE (recommended)", "Xfce (light)", "Cinnamon (for non-advanced Linux users)", "LXQt (very very light)"]))
        for row in (self.name, self.user, self.pw, self.pw2, self.desk):
            box.add(row)
        page.add(box)
        self.err = Gtk.Label(wrap=True, xalign=0, margin_start=18, margin_end=18)
        self.err.add_css_class("error-text")
        errors = Adw.PreferencesGroup()
        errors.set_visible(False)
        errors.add(self.err)
        page.add(errors)
        self.err_group = errors

    def present(self):
        self.d.present(self.win)

    def on_username_changed(self, row, _pspec=None):
        text = row.get_text()
        lower = text.lower()
        if lower != text:
            try:
                position = row.get_position()
            except Exception:
                position = len(lower)
            row.set_text(lower)
            try:
                row.set_position(min(position, len(lower)))
            except Exception:
                pass

    def submit(self, *_):
        try:
            name = V.session_name(self.name.get_text().strip())
            user = self.user.get_text().strip() or client.generate_username()
            V.username(user)
            short = settings.load()["allow_short_passwords"]
            pw = V.password(self.pw.get_text(), allow_short=short)
            if pw != self.pw2.get_text():
                raise V.ValidationError("the two passwords differ")
        except V.ValidationError as e:
            self.err_group.set_visible(True)
            self.err.set_label(str(e))
            return
        desktop = list(V.DESKTOPS)[self.desk.get_selected()]
        self.err.set_label("")
        self.go.set_sensitive(False)
        self.go.set_label("Creating…")

        def done(_res, err):
            if err:
                self.go.set_sensitive(True)
                self.go.set_label("Create")
                self.err_group.set_visible(True)
                self.err.set_label(str(err))
            else:
                self.apply_defaults(user)
                self.d.close()
                self.win.toast_msg(f"Created “{name}”")
                self.win.refresh(force=True)
        run_async(lambda: client.create(name, user, pw, desktop=desktop), done)

    @staticmethod
    def apply_defaults(user):
        defaults = settings.load().get("defaults") or {}
        try:
            client.set_gpu_mode(user, defaults.get("gpu", "auto"))
            for app_id, _label, _command, fallback in client.APPS:
                cfg = (defaults.get("autostart") or {}).get(app_id) or {}
                client.save_autostart(user, app_id, enabled=bool(cfg.get("enabled", False)),
                                      delay=int(cfg.get("delay", fallback)))
            for setter, key, fallback in (
                    (client.set_game_gpu, "game_gpu", "auto"),
                    (client.cordial_client, "client", "cordial"),
                    (client.cordial_render, "render", "auto")):
                try:
                    setter(user, defaults.get(key, fallback))
                except Exception:
                    pass
        except Exception:
            pass


class CordialProfileForm:
    def __init__(self, win, picker, name="", username="", edit=False, parent=None):
        self.win, self.picker = win, picker
        self.parent = parent or win
        self.edit = edit
        self.d = Adw.Dialog(title="Roblox username" if edit else "New Cordial profile",
                            content_width=420)
        view = Adw.ToolbarView()
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.d.close())
        self.save_button = Gtk.Button(label="Save")
        self.save_button.add_css_class("suggested-action")
        self.save_button.connect("clicked", self.save)
        header.pack_start(cancel)
        header.pack_end(self.save_button)
        view.add_top_bar(header)
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(
            title="Profile", description="Each profile keeps its own Roblox login and settings.")
        self.name = Adw.EntryRow(title="Profile name")
        self.username = Adw.EntryRow(title="Roblox username (optional)")
        self.name.set_text(name)
        self.username.set_text(username)
        if edit:
            self.name.set_editable(False)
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
        self.d.present(self.parent)

    def save(self, *_):
        name, username = self.name.get_text().strip(), self.username.get_text().strip()
        if not name:
            self.show_error("Enter a profile name.")
            return
        fn = (lambda: client.profile_label(name, username)) if self.edit else \
             (lambda: client.profile_create(name, username))
        self.save_button.set_sensitive(False)

        def done(_res, err):
            self.save_button.set_sensitive(True)
            if err:
                self.show_error(str(err))
                return
            self.d.close()
            self.picker.refresh()

        run_async(fn, done)

    def show_error(self, text):
        self.err.set_visible(True)
        self.err.set_label(text)


class CordialProfilePicker:
    def __init__(self, win, session, on_change=None):
        self.win, self.session, self.on_change = win, session, on_change
        self.user = session["username"]
        self.d, header, page = form_dialog("Cordial profile", width=560)
        done = Gtk.Button(label="Done")
        done.add_css_class("suggested-action")
        done.connect("clicked", lambda *_: self.d.close())
        header.pack_end(done)
        group = Adw.PreferencesGroup(
            title="Cordial profiles",
            description="The profile chosen here is used by ReRDP Cordial and by Revo in this session.")
        self.rows = {}
        self.form = None
        self.group = group
        page.add(group)
        actions = Adw.PreferencesGroup()
        new = Gtk.Button(label="New profile…", halign=Gtk.Align.START)
        new.connect("clicked", lambda *_: self.open_form())
        actions.add(new)
        page.add(actions)
        self.refresh()

    def open_form(self, profile=None):
        CordialProfileForm(
            self.win, self,
            name=profile["name"] if profile else "",
            username=profile["username"] if profile else "",
            edit=bool(profile), parent=self.d).present()

    def present(self):
        self.d.present(self.win)

    def refresh(self):
        for row in list(self.rows):
            self.group.remove(row)
        self.rows = {}
        try:
            client.profile_import()
            catalog = client.profile_catalog()
            selected = (client.cordial_status(self.user).get("profile") or {}).get("name")
        except Exception as e:
            row = Adw.ActionRow(title="Could not load Cordial profiles", subtitle=str(e))
            self.group.add(row)
            self.rows[row] = None
            return
        if not catalog["profiles"]:
            row = Adw.ActionRow(title="No profiles yet", subtitle="Create one to sign in.")
            self.group.add(row)
            self.rows[row] = None
            return
        for profile in catalog["profiles"]:
            title = profile["title"]
            if profile["name"] == selected:
                title += "  ✓"
            subtitle = ("In use by " + profile["busy_session"]) if profile.get("busy") else \
                ("Username label: " + profile["username"] if profile["username"] else "No username label")
            row = Adw.ActionRow(title=title, subtitle=subtitle)
            use = Gtk.Button(label="Selected" if profile["name"] == selected else "Use",
                             valign=Gtk.Align.CENTER)
            use.set_sensitive(not profile.get("busy") or profile["name"] == selected)
            use.connect("clicked", lambda _b, n=profile["name"]: self.use(n, use))
            row.add_suffix(use)
            edit = Gtk.Button(icon_name="document-edit-symbolic", tooltip_text="Edit Roblox username",
                              valign=Gtk.Align.CENTER)
            edit.connect("clicked", lambda _b, p=profile: self.open_form(p))
            row.add_suffix(edit)
            remove = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Delete profile",
                                valign=Gtk.Align.CENTER)
            remove.add_css_class("destructive-action")
            remove.set_sensitive(not profile.get("busy"))
            remove.connect("clicked", lambda _b, p=profile: self.confirm_delete(p))
            row.add_suffix(remove)
            self.group.add(row)
            self.rows[row] = profile

    def confirm_delete(self, profile):
        d = Adw.AlertDialog.new(f"Delete profile \u201c{profile['name']}\u201d?",
                                "Its Roblox login, settings and local data are removed permanently.")
        d.add_response("cancel", "Cancel")
        d.add_response("delete", "Delete")
        d.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        d.set_default_response("cancel")

        def done(_d, response):
            if response != "delete":
                return

            def finished(_res, err):
                if err:
                    alert(self.win, "Could not delete the profile", str(err))
                    return
                self.win.toast_msg("Profile deleted.")
                self.refresh()
                if self.on_change:
                    self.on_change()

            run_async(lambda: client.profile_delete(profile["name"]), finished)

        d.connect("response", done)
        d.present(self.win)

    def use(self, name, button):
        button.set_sensitive(False)

        def done(res, err):
            if err:
                button.set_sensitive(True)
                alert(self.win, "Could not select the profile", str(err))
                return
            self.refresh()
            if self.on_change:
                self.on_change()
            missing = (res or {}).get("missing") or []
            if missing:
                names = ", ".join("Cordial" if "Cordial" in app else "Revolution Macro" for app in missing)
                self.win.toast_msg(f"Profile set, but {names} is not installed.")
                alert(self.win, "Missing app",
                      f"The profile was selected, but {names} is not installed. "
                      "Install it from Flathub, then launch it again.")
            else:
                self.win.toast_msg(f"Cordial profile set to “{name}”. Launchers installed in this session.")

        run_async(lambda: client.cordial_select(self.user, name), done)


def show_check_dialog(win, session):
    """Visible setup check shared by the session card, settings and problem buttons."""
    try:
        data = client.diagnose_session(session["username"])
        issues = data.get("issues", [])
        revo = data.get("revo", [])
    except Exception as e:
        alert(win, "Could not run the check", str(e))
        return
    dialog, header, page = form_dialog("Setup check", width=640)
    close = Gtk.Button(label="Done")
    close.add_css_class("suggested-action")
    close.connect("clicked", lambda *_: dialog.close())
    header.pack_end(close)
    group = Adw.PreferencesGroup(title=session["name"])
    if not issues:
        group.add(Adw.ActionRow(title="No known problems found",
                                subtitle="Cordial, Revo and the session state look correct."))
    icons = {"error": "dialog-error-symbolic", "warning": "dialog-warning-symbolic",
             "info": "dialog-information-symbolic"}
    for issue in issues:
        row = Adw.ActionRow(title=issue["title"],
                            subtitle=issue["detail"] + "\nFix: " + issue["fix"])
        row.set_subtitle_selectable(True)
        image = Gtk.Image.new_from_icon_name(icons.get(issue["severity"],
                                                       "dialog-information-symbolic"))
        row.add_prefix(image)
        group.add(row)
    page.add(group)
    activity = Adw.PreferencesGroup(title="Revo activity")
    if not revo:
        activity.add(Adw.ActionRow(title="No recent Revo activity",
                                   subtitle="Start Revo in this session to see what it is doing."))
    for line in revo:
        row = Adw.ActionRow(title=line.get("message", ""),
                            subtitle=line.get("time", ""))
        row.set_subtitle_selectable(True)
        activity.add(row)
    page.add(activity)
    dialog.present(win)


class SessionSettings:
    def __init__(self, win, s):
        self.win, self.s = win, s
        self.d, header, pages = category_dialog(s["name"], [
            ("Info", "help-about-symbolic"), ("Display", "video-display-symbolic"),
            ("Roblox", "applications-games-symbolic"),
            ("Startup", "media-playback-start-symbolic"), ("Session graphics", "applications-graphics-symbolic"),
            ("Other", "emblem-system-symbolic")])
        close = Gtk.Button(label="Done")
        close.add_css_class("suggested-action")
        close.connect("clicked", lambda *_: self.d.close())
        header.pack_end(close)
        check_header = Gtk.Button(label="Check session")
        check_header.set_tooltip_text("Check this session for known problems and fixes")
        check_header.connect("clicked", self.on_diagnose)
        header.pack_start(check_header)
        info = Adw.PreferencesGroup(title="Session")
        for title, value in (("Account", s["username"]), ("Desktop", s["desktop"].upper()),
                             ("Screen size (on start)", s.get("geometry", "1366x768"))):
            info.add(Adw.ActionRow(title=title, subtitle=value))
        problem_row = Adw.ActionRow(title="Something not working?",
                                    subtitle="Check this session for known problems and fixes")
        check_top = Gtk.Button(label="Check this session", valign=Gtk.Align.CENTER)
        check_top.add_css_class("suggested-action")
        check_top.connect("clicked", self.on_diagnose)
        problem_row.add_suffix(check_top)
        info.add(problem_row)
        self.name_row = Adw.EntryRow(title="Session name")
        self.name_row.set_text(s["name"])
        rename = Gtk.Button(label="Rename", valign=Gtk.Align.CENTER)
        rename.connect("clicked", self.on_rename)
        self.name_row.add_suffix(rename)
        self.name_row.connect("apply", self.on_rename)
        info.add(self.name_row)
        pages["Info"].add(info)
        desktop_group = Adw.PreferencesGroup(
            title="Desktop", description="Change the desktop used the next time this session starts.")
        self.desktop_row = Adw.ComboRow(title="Desktop", model=Gtk.StringList.new(
            ["MATE (recommended)", "Xfce (light)", "Cinnamon (for non-advanced Linux users)", "LXQt (very very light)"]))
        self.desktop_row.set_selected(list(V.DESKTOPS).index(s["desktop"]))
        self.desktop_row.set_sensitive(not s["running"])
        self.desktop_row.connect("notify::selected", self.on_desktop)
        desktop_group.add(self.desktop_row)
        pages["Display"].add(desktop_group)
        resolution_group = Adw.PreferencesGroup(
            title="Resolution", description="Lower 16:9 resolutions can improve FPS and consistency in Revo. "
                                            "Applies from the next session start.")
        self._geometry_modes = ["1280x720", "1366x768", "1600x900", "1920x1080"]
        current_geometry = s.get("geometry", "1366x768")
        if current_geometry not in self._geometry_modes:
            self._geometry_modes.append(current_geometry)
        self.geometry_row = Adw.ComboRow(
            title="Desktop resolution",
            model=Gtk.StringList.new([g + " (16:9)" for g in self._geometry_modes]))
        self.geometry_row.set_selected(self._geometry_modes.index(current_geometry))
        self.geometry_row.set_sensitive(not s["running"])
        self.geometry_row.connect("notify::selected", self.on_geometry)
        self.geometry_row.add_suffix(hint("Lower resolution can help Revo FPS. Stop the session before changing it."))
        resolution_group.add(self.geometry_row)
        pages["Display"].add(resolution_group)
        opts = Adw.PreferencesGroup(title="Window")
        self.clip = Adw.SwitchRow(title="Share clipboard with this window",
                                  subtitle="Off keeps copy and paste inside the session. "
                                           "Applies the next time the window is opened.")
        self.clip.set_active(client.clipboard_enabled(s["username"]))
        self.clip.connect("notify::active", self.on_clip)
        self.clip.add_suffix(hint("Shares the clipboard between this session and your desktop. Applies the next time the window opens."))
        opts.add(self.clip)
        pages["Display"].add(opts)
        cordial = Adw.PreferencesGroup(
            title="Cordial",
            description="Choose the Roblox account this session uses. Revo follows this profile.")
        self.cordial_row = Adw.ActionRow(title="Cordial profile")
        change = Gtk.Button(label="Change…", valign=Gtk.Align.CENTER)
        change.connect("clicked", self.on_cordial)
        self.cordial_row.add_suffix(change)
        self.cordial_row.add_suffix(hint("The Roblox account Cordial and Revo use in this session."))
        cordial.add(self.cordial_row)
        client_modes = ("cordial", "sober")
        self.client_row = Adw.ComboRow(
            title="Roblox client",
            subtitle="Revo starts the chosen client. Sober is passed through untouched, "
                     "for single-instance macro setups.")
        self.client_row.set_model(Gtk.StringList.new(["Cordial", "Sober"]))
        try:
            mode = client.cordial_client(s["username"]).get("value", "cordial")
        except Exception:
            mode = "cordial"
        self.client_row.set_selected(client_modes.index(mode) if mode in client_modes else 0)
        self.client_row.connect("notify::selected", lambda r, _p: self.on_client(r, client_modes))
        self.client_row.add_suffix(hint("Cordial runs through ReRDP with profiles and masking. Sober is started untouched."))
        cordial.add(self.client_row)
        fps_modes = cordial_profiles.FPS_MODES
        fps_labels = ["Cordial default"] + [f"{value} FPS" for value in fps_modes[1:]] + ["Custom..."]
        self.fps_row = Adw.ComboRow(
            title="FPS limit",
            subtitle="Blocks Cordial above this frame rate. Applies from the next launch.",
            model=Gtk.StringList.new(fps_labels))
        try:
            current_fps = client.cordial_fps(s["username"]).get("value", "default")
        except Exception:
            current_fps = "default"
        custom_fps = current_fps if current_fps not in fps_modes and str(current_fps).isdigit() else "60"
        if current_fps in fps_modes:
            self.fps_row.set_selected(fps_modes.index(current_fps))
        elif str(current_fps).isdigit() and cordial_profiles.valid_fps(current_fps):
            self.fps_row.set_selected(len(fps_modes))
        else:
            self.fps_row.set_selected(0)
        self.fps_spin = Adw.SpinRow.new_with_range(cordial_profiles.FPS_CUSTOM_MIN,
                                                   cordial_profiles.FPS_CUSTOM_MAX, 1)
        self.fps_spin.set_title("Custom FPS limit")
        self.fps_spin.set_value(float(custom_fps))
        self.fps_spin.set_sensitive(self.fps_row.get_selected() == len(fps_modes))
        self.fps_spin.connect("notify::value", lambda r, _p: self.on_custom_fps(r))
        self.fps_spin.add_suffix(hint("Exact Cordial frame cap from 1 to 1000 FPS. Applies from the next launch."))
        self.fps_row.connect("notify::selected", lambda r, _p: self.on_fps(r, fps_modes))
        self.fps_row.add_suffix(hint("Cordial's Roblox frame rate cap for this session. Pick Custom for any value from 1 to 1000."))
        cordial.add(self.fps_row)
        cordial.add(self.fps_spin)
        self.fps_warning = Adw.ActionRow(
            title="Low FPS warning",
            subtitle="Below 20 FPS can make Roblox physics and movement less stable. Only use this if you know why you need it.")
        self.fps_warning.add_prefix(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
        self.fps_warning.set_visible(False)
        cordial.add(self.fps_warning)
        self.update_fps_warning()
        cordial.add(Adw.ActionRow(
            title="Launchers",
            subtitle="ReRDP Cordial, ReRDP Cordial Login (Wayland) and ReRDP Revolution Macro "
                     "are added to this session's desktop and app menu."))
        pages["Roblox"].add(cordial)
        self.update_cordial_row()
        auto = Adw.PreferencesGroup(
            title="Start automatically with the session",
            description="Runs inside the session each time it starts. Changes apply from the next start.")
        hints = {"cordial": "Starts ReRDP Cordial in this session.",
                 "revo": "Starts ReRDP Revolution Macro in this session."}
        self.auto_rows = {}
        cfg = client.autostart_config(s["username"])
        for app_id, label, _default, _delay in client.APPS:
            sw = Adw.SwitchRow(title=f"Start {label}", subtitle=hints.get(app_id, ""))
            sw.add_suffix(hint("Starts this app when the session desktop starts."))
            sw.set_active(cfg[app_id]["enabled"])
            wait = Adw.SpinRow.new_with_range(0, 600, 1)
            wait.set_title("Wait before starting (seconds)")
            wait.add_suffix(hint("Delay so the desktop is ready before the app opens."))
            wait.set_value(cfg[app_id]["delay"])
            wait.set_sensitive(sw.get_active())
            sw.connect("notify::active", lambda r, _p, a=app_id, w=wait: self.on_autostart(a, r, w))
            wait.connect("notify::value", lambda r, _p, a=app_id: client.save_autostart(
                s["username"], a, delay=int(r.get_value())))
            auto.add(sw)
            auto.add(wait)
            self.auto_rows[app_id] = (sw, wait)
        pages["Startup"].add(auto)
        gfx = Adw.PreferencesGroup(
            title="Graphics",
            description="For Cordial or other 3D apps, try the NVIDIA GPU if listed. Automatic is a good general default; "
                        "use Software for troubleshooting. Applies from the next start.")
        self.nodes = client.render_nodes()
        # NVIDIA is offered too. The helper keeps Xvnc on a Mesa/automatic node and
        # routes the NVIDIA choice to Vulkan/3D apps so the session still starts.
        server_nodes = list(self.nodes)
        labels = ["Software (stable)", "GPU: automatic (default)"] + [f"GPU: {lab}" for _p, lab in server_nodes]
        self.gpu_row = Adw.ComboRow(title="Graphics", model=Gtk.StringList.new(labels))
        modes = ["off", "auto"] + [p for p, _l in server_nodes]
        cur = client.gpu_mode(s["username"])
        self.gpu_row.set_selected(modes.index(cur) if cur in modes else (0 if cur == "off" else 1))
        self.gpu_row.connect("notify::selected", lambda r, _p: client.set_gpu_mode(s["username"], modes[r.get_selected()]))
        self.gpu_row.add_suffix(hint("Automatic lets the session choose. A specific GPU pins that session's desktop and GL apps to it."))
        gfx.add(self.gpu_row)
        game_modes, game_labels = client.game_gpu_choices(self.nodes)
        self.game_row = Adw.ComboRow(
            title="Games use",
            subtitle="Which GPU Vulkan games use (e.g. Sober). OpenGL apps stay on the session GPU. "
                     "Applies from the next start.",
            model=Gtk.StringList.new(game_labels))
        current_game = client.game_gpu(s["username"])
        self.game_row.set_selected(game_modes.index(current_game) if current_game in game_modes else 0)
        self.game_row.connect("notify::selected",
                              lambda r, _p: client.set_game_gpu(s["username"], game_modes[r.get_selected()]))
        self.game_row.add_suffix(hint("Which GPU Vulkan games use in this session. Automatic follows the session GPU."))
        gfx.add(self.game_row)
        pages["Session graphics"].add(gfx)
        danger = Adw.PreferencesGroup(title="Remove this session")
        delete = Gtk.Button(label="Delete session…", halign=Gtk.Align.START)
        delete.add_css_class("destructive-action")
        delete.connect("clicked", self.on_delete)
        danger.add(delete)
        pages["Other"].add(danger)

    def present(self):
        self.d.present(self.win)

    def on_autostart(self, app_id, row, wait):
        enabled = row.get_active()
        wait.set_sensitive(enabled)
        client.save_autostart(self.s["username"], app_id, enabled=enabled)

    def update_cordial_row(self):
        try:
            row = client.cordial_status(self.s["username"]).get("profile")
        except Exception as e:
            self.cordial_row.set_subtitle(f"Could not read the selection: {e}")
            return
        if not row:
            self.cordial_row.set_subtitle("Not selected, choose a profile")
        else:
            self.cordial_row.set_subtitle(row["title"] + (" · in use" if row.get("busy") else ""))

    def on_cordial(self, *_):
        CordialProfilePicker(self.win, self.s, self.update_cordial_row).present()

    def on_diagnose(self, *_):
        show_check_dialog(self.win, self.s)

    def on_rename(self, *_):
        name = self.name_row.get_text().strip()
        if name == self.s["name"]:
            return
        try:
            client.rename_session(self.s["username"], name)
        except Exception as e:
            alert(self.d, "Could not rename session", str(e))
            return
        self.s["name"] = name
        self.win.toast_msg(f"Renamed to “{name}”.")
        self.win.refresh(force=True)

    def on_client(self, row, modes):
        mode = modes[row.get_selected()]
        try:
            client.cordial_client(self.s["username"], mode)
        except Exception as e:
            alert(self.d, "Could not save client choice", str(e))
            return
        self.win.toast_msg(f"Roblox client set to {mode}. Applies from the next launch.")

    def on_render(self, row, modes):
        mode = modes[row.get_selected()]
        try:
            client.cordial_render(self.s["username"], mode)
        except Exception as e:
            alert(self.d, "Could not save rendering mode", str(e))
            return
        self.win.toast_msg(f"Cordial rendering set to {mode}. Applies from the next launch.")

    def update_fps_warning(self):
        custom = self.fps_row.get_selected() == len(cordial_profiles.FPS_MODES)
        self.fps_warning.set_visible(bool(custom and self.fps_spin.get_value() < 20))

    def on_geometry(self, row, _p):
        geometry = self._geometry_modes[row.get_selected()]
        if geometry == self.s.get("geometry", "1366x768"):
            return
        row.set_sensitive(False)

        def done(_res, err):
            row.set_sensitive(not self.s["running"])
            if err:
                row.set_selected(self._geometry_modes.index(self.s.get("geometry", "1366x768")))
                alert(self.d, "Could not change resolution", str(err))
                return
            self.s["geometry"] = geometry
            self.win.toast_msg(f"Resolution set to {geometry} for the next start.")
        run_async(lambda: client.set_geometry(self.s["username"], geometry), done)

    def on_fps(self, row, modes):
        index = row.get_selected()
        custom = index == len(modes)
        self.fps_spin.set_sensitive(custom)
        self.update_fps_warning()
        mode = str(int(self.fps_spin.get_value())) if custom else modes[index]
        try:
            client.cordial_fps(self.s["username"], mode)
        except Exception as e:
            alert(self.d, "Could not save FPS limit", str(e))
            return
        label = "Cordial default" if mode == "default" else f"{mode} FPS"
        self.win.toast_msg(f"Cordial FPS limit set to {label}. Applies from the next launch.")

    def on_custom_fps(self, row):
        if self.fps_row.get_selected() != len(cordial_profiles.FPS_MODES):
            return
        mode = str(int(row.get_value()))
        self.update_fps_warning()
        try:
            client.cordial_fps(self.s["username"], mode)
        except Exception as e:
            alert(self.d, "Could not save FPS limit", str(e))
            return
        self.win.toast_msg(f"Cordial FPS limit set to {mode} FPS. Applies from the next launch.")

    def on_clip(self, row, _p):
        st = settings.load()
        st["clipboard"][self.s["username"]] = row.get_active()
        settings.save(st)

    def on_desktop(self, row, _p):
        desktop = tuple(V.DESKTOPS)[row.get_selected()]
        if desktop == self.s["desktop"]:
            return
        row.set_sensitive(False)

        def done(_res, err):
            row.set_sensitive(not self.s["running"])
            if err:
                row.set_selected(tuple(V.DESKTOPS).index(self.s["desktop"]))
                alert(self.d, "Could not change desktop", str(err))
                return
            self.s["desktop"] = desktop
            self.win.toast_msg(f"Desktop changed to {desktop.upper()}")
            self.win.refresh(force=True)
        run_async(lambda: client.set_desktop(self.s["username"], desktop), done)

    def on_delete(self, *_):
        s = self.s
        confirm(self.d, f"Delete “{s['name']}”?",
                f"This stops the session and permanently deletes the account “{s['username']}” and its home folder, "
                "including everything installed or saved in it.", "Delete", self.do_delete)

    def do_delete(self):
        user = self.s["username"]
        self.d.close()
        self.win.busy.add(user)
        self.win.refresh(force=True)
        self.win.run_op(user, lambda: client.delete(user), "Could not delete the session",
                        f"Deleted “{self.s['name']}”", expect_stopped=True)


class CreditsDialog:
    def __init__(self, win):
        self.win = win
        self.d, header, page = form_dialog("Credits")
        close = Gtk.Button(label="Done")
        close.add_css_class("suggested-action")
        close.connect("clicked", lambda *_: self.d.close())
        header.pack_end(close)
        group = Adw.PreferencesGroup(title="Thank you")
        for name, role in (("Pringle", "Development Help"), ("Umut", "Development Help"),
                           ("Vicious", "tester"), ("Wtbking", "tester"), ("s1-4r", "tester"),
                           ("Liam", "Creator of revolution macro")):
            group.add(Adw.ActionRow(title=name, subtitle=role))
        page.add(group)

    def present(self):
        self.d.present(self.win)


class WebhookSettings:
    """Webhook controls embedded as a Settings page."""

    def __init__(self, win, page):
        self.win = win
        cfg = settings.load()["webhook"]
        master = Adw.PreferencesGroup(
            title="Webhook",
            description="Monitoring follows running sessions, even when the ReRDP window is closed.")
        self.enabled = Adw.SwitchRow(title="Enable webhook")
        self.enabled.set_active(cfg["enabled"])
        master.add(self.enabled)
        page.add(master)
        endpoint = Adw.PreferencesGroup(title="Discord")
        self.url = Adw.PasswordEntryRow(title="Discord webhook URL")
        self.url.set_text(cfg["url"])
        self.user_id = Adw.EntryRow(title="Discord user ID (optional)")
        self.user_id.set_text(cfg["user_id"])
        self.ping_errors = Adw.SwitchRow(title="Ping this user on errors",
                                         subtitle="Usage reports never ping. Leave the user ID blank for no mentions.")
        self.ping_errors.set_active(cfg["ping_errors"])
        for row in (self.url, self.user_id, self.ping_errors):
            endpoint.add(row)
        page.add(endpoint)
        reports = Adw.PreferencesGroup(title="Notifications")
        self.usage = Adw.SwitchRow(title="Usage Report",
                                   subtitle="Session CPU, private RAM and uptime; system RAM, GPU, VRAM and available CPU temperature.")
        self.usage.set_active(cfg["usage_enabled"])
        self.errors = Adw.SwitchRow(title="Error notifications",
                                    subtitle="Operation failures, unexpected stops and repeatedly unresponsive VNC servers.")
        self.errors.set_active(cfg["errors_enabled"])
        reports.add(self.usage)
        reports.add(self.errors)
        page.add(reports)
        self.usage_options = Adw.PreferencesGroup(title="Usage report schedule")
        self.interval = Adw.ComboRow(title="Report every",
                                     model=Gtk.StringList.new(["15 minutes", "30 minutes", "Hour", "Custom"]))
        presets = (15, 30, 60)
        self.interval.set_selected(presets.index(cfg["interval_minutes"])
                                   if cfg["interval_minutes"] in presets else 3)
        self.custom = Adw.SpinRow.new_with_range(1, 10080, 1)
        self.custom.set_title("Custom interval (minutes)")
        self.custom.set_value(cfg["interval_minutes"])
        self.aligned = Adw.SwitchRow(title="Align to clock",
                                     subtitle="For 15 minutes: :00, :15, :30, :45 in local time. "
                                              "Off counts elapsed minutes from monitoring start.")
        self.aligned.set_active(cfg["align_clock"])
        for row in (self.interval, self.custom, self.aligned):
            self.usage_options.add(row)
        page.add(self.usage_options)
        footer = Adw.PreferencesGroup()
        self.err = Gtk.Label(wrap=True, xalign=0, visible=False)
        self.err.add_css_class("error-text")
        footer.add(self.err)
        save_row = Adw.ActionRow(title="Apply webhook settings")
        save = Gtk.Button(label="Save")
        self.save_button = save
        save.add_css_class("suggested-action")
        save.set_valign(Gtk.Align.CENTER)
        save.connect("clicked", self.save)
        save_row.add_suffix(save)
        footer.add(save_row)
        page.add(footer)
        self.groups = (endpoint, reports, self.usage_options)
        for row, prop in ((self.enabled, "active"), (self.usage, "active"),
                          (self.errors, "active"), (self.interval, "selected")):
            row.connect("notify::" + prop, lambda *_: self.update_controls())
        self.update_controls()

    def update_controls(self):
        for group in self.groups:
            group.set_sensitive(self.enabled.get_active())
        self.usage_options.set_visible(self.usage.get_active())
        self.custom.set_visible(self.interval.get_selected() == 3)
        self.ping_errors.set_sensitive(self.errors.get_active())

    def save(self, *_):
        choice = self.interval.get_selected()
        cfg = dict(settings.load()["webhook"])
        cfg.update({
            "enabled": self.enabled.get_active(), "url": self.url.get_text().strip(),
            "user_id": self.user_id.get_text().strip(), "ping_errors": self.ping_errors.get_active(),
            "usage_enabled": self.usage.get_active(), "errors_enabled": self.errors.get_active(),
            "interval_minutes": (15, 30, 60)[choice] if choice < 3 else int(self.custom.get_value()),
            "align_clock": self.aligned.get_active(),
        })
        try:
            if cfg["enabled"]:
                webhook.validate_url(cfg["url"])
                webhook.validate_user_id(cfg["user_id"])
            state = settings.load()
            state["webhook"] = webhook.config(cfg)
            settings.save(state)
            if not cfg["enabled"]:
                webhook.acknowledge([e["id"] for e in webhook.events()])
        except (ValueError, OSError):
            self.err.set_visible(True)
            self.err.set_label("Enter a Discord HTTPS webhook URL and an optional 17–20 digit user ID. "
                               "Settings must be writable.")
            return
        self.err.set_visible(False)
        self.win.toast_msg("Webhook settings saved")
        run_async(webhook.ensure_monitor, lambda *_: None)


def category_dialog(title, categories, width=860, height=680):
    d = Adw.Dialog(title=title, content_width=width, content_height=height)
    d.add_css_class("rerdp-dialog")
    view = Adw.ToolbarView()
    header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
    header.add_css_class("flat")
    view.add_top_bar(header)
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
    side = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE, width_request=200)
    side.add_css_class("settings-sidebar")
    stack = Gtk.Stack(hexpand=True, transition_type=Gtk.StackTransitionType.NONE)
    pages = {}
    for name, icon in categories:
        entry = Gtk.ListBoxRow()
        box = Gtk.Box(spacing=10, margin_start=8, margin_end=8, margin_top=8, margin_bottom=8)
        if icon == "heart":
            image = Gtk.Label(label="♥")
            image.add_css_class("sidebar-heart")
        else:
            image = Gtk.Image(icon_name=icon)
            image.set_pixel_size(16)
        box.append(image)
        box.append(Gtk.Label(label=name, xalign=0))
        entry.set_child(box)
        entry.category = name
        side.append(entry)
        page = Adw.PreferencesPage()
        page.set_margin_bottom(16)
        stack.add_named(page, name)
        pages[name] = page
    side.connect("row-selected", lambda _l, r: stack.set_visible_child_name(r.category) if r else None)
    side.select_row(side.get_row_at_index(0))
    row.append(side)
    row.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
    stack.set_vexpand(True)
    row.append(stack)
    view.set_content(row)
    d.set_child(view)
    d.sidebar, d.stack = side, stack
    return d, header, pages


class SettingsDialog:
    def __init__(self, win):
        self.win = win
        self.d, header, pages = category_dialog("Settings", [
            ("Info", "help-about-symbolic"), ("Appearance", "video-display-symbolic"),
            ("Startup & recovery", "media-playback-start-symbolic"),
            ("Roblox defaults", "applications-games-symbolic"),
            ("Drivers & graphics", "applications-graphics-symbolic"),
            ("Webhook", "mail-send-symbolic"), ("Contact me", "mail-message-symbolic"),
            ("License", "text-x-generic-symbolic"),
            ("Credits", "heart"), ("Other", "emblem-system-symbolic")])
        self.pages = pages
        self.sidebar, self.stack = self.d.sidebar, self.d.stack
        close = Gtk.Button(label="Done")
        close.add_css_class("suggested-action")
        close.connect("clicked", lambda *_: self.d.close())
        header.pack_end(close)
        appearance = Adw.PreferencesGroup(
            title="Appearance", description="Solid surfaces with a single accent colour.")
        current_theme = settings.load().get("theme", "slate")
        if current_theme not in THEMES:
            current_theme = "slate"
        self._theme_keys = list(BASIC_THEMES if current_theme in BASIC_THEMES else GRADIENT_THEMES)
        self._updating_theme_controls = False
        self.theme_category = Adw.ComboRow(title="Theme style", model=Gtk.StringList.new(["Basic", "Gradients"]))
        self.theme_category.set_selected(0 if current_theme in BASIC_THEMES else 1)
        self.theme_choice = Adw.ComboRow(title="Color theme",
                                         model=Gtk.StringList.new([THEMES[k][0] for k in self._theme_keys]))
        self.theme_choice.set_selected(self._theme_keys.index(current_theme))
        self.theme_category.connect("notify::selected", self.on_theme_category)
        self.theme_choice.connect("notify::selected", self.on_theme_selected)
        self.theme_category.add_suffix(hint("Basic themes use flat colors. Gradients blend two colors across the header and cards."))
        appearance.add(self.theme_category)
        self.theme_choice.add_suffix(hint("Pick the color palette for the ReRDP window."))
        appearance.add(self.theme_choice)
        pages["Appearance"].add(appearance)
        pw = Adw.PreferencesGroup(title="Passwords")
        self.short = Adw.SwitchRow(title="Allow short passwords",
                                   subtitle="Allows passwords under 8 characters. Less secure and not recommended.")
        self.short.set_active(settings.load()["allow_short_passwords"])
        self.short.connect("notify::active", self.on_short)
        pw.add(self.short)
        pages["Other"].add(pw)
        recovery_box = Adw.PreferencesGroup(title="Session recovery")
        self.auto_restart = Adw.SwitchRow(
            title="Auto-restart after unexpected session exit",
            subtitle="While ReRDP is open, restart a session that ends on its own (up to 3 times per 10 minutes). "
                     "May ask for authorization. Failed starts need manual attention. "
                     "Recovery notices are sent when webhooks are enabled.")
        self.auto_restart.set_active(settings.load()["auto_restart"])
        self.auto_restart.connect("notify::active", self.on_auto_restart)
        self.revo_f1 = Adw.SwitchRow(
            title="Start Revo macro after auto-restart",
            subtitle="Presses F1 when Revo loads after ReRDP auto-restarts a crashed session. "
                     "Normal session starts do not press F1.")
        self.revo_f1.set_active(settings.load()["revo_f1_after_restart"])
        self.revo_f1.connect("notify::active", self.on_revo_f1)
        recovery_box.add(self.revo_f1)
        self.auto_restart.add_suffix(hint("Restarts a session that exits on its own, up to three times in ten minutes."))
        recovery_box.add(self.auto_restart)
        pages["Startup & recovery"].add(recovery_box)
        startup = Adw.PreferencesGroup(
            title="Startup apps", description="Cordial and Revolution Macro are configured separately for each session.")
        startup.add(Adw.ActionRow(title="Per-session autostart", subtitle="Session card → gear icon → Autostart"))
        pages["Startup & recovery"].add(startup)
        defaults = settings.load()["defaults"]
        new_auto = Adw.PreferencesGroup(
            title="Defaults for new sessions",
            description="Applied once when a session is created. Existing sessions keep their own settings.")
        self.default_cordial = Adw.SwitchRow(title="Start ReRDP Cordial automatically")
        self.default_cordial_wait = Adw.SpinRow.new_with_range(0, 600, 1)
        self.default_cordial_wait.set_title("Cordial wait (seconds)")
        self.default_revo = Adw.SwitchRow(title="Start ReRDP Revolution Macro automatically")
        self.default_revo_wait = Adw.SpinRow.new_with_range(0, 600, 1)
        self.default_revo_wait.set_title("Revolution Macro wait (seconds)")
        for app_id, row, wait in (("cordial", self.default_cordial, self.default_cordial_wait),
                                  ("revo", self.default_revo, self.default_revo_wait)):
            saved = defaults["autostart"][app_id]
            row.set_active(saved["enabled"])
            wait.set_value(saved["delay"])
            wait.set_sensitive(saved["enabled"])
            row.connect("notify::active", lambda r, _p, a=app_id, w=wait: self.on_default_autostart(a, r, w))
            wait.connect("notify::value", lambda r, _p, a=app_id: self.on_default_delay(a, r))
            new_auto.add(row)
            new_auto.add(wait)
        pages["Startup & recovery"].add(new_auto)
        roblox_defaults = Adw.PreferencesGroup(
            title="Defaults for new sessions",
            description="Profile and the live client choice are on each session card, under Roblox.")
        self.default_client = Adw.ComboRow(
            title="Roblox client",
            model=Gtk.StringList.new(["Cordial", "Sober"]))
        self.default_client.set_selected(0 if defaults.get("client", "cordial") == "cordial" else 1)
        self.default_client.connect(
            "notify::selected",
            lambda r, _p: self.save_default("client", ("cordial", "sober")[r.get_selected()]))
        roblox_defaults.add(self.default_client)
        pages["Roblox defaults"].add(roblox_defaults)
        previews = Adw.PreferencesGroup(
            title="Session previews",
            description="How often the card thumbnails refresh, and whether they pause when another window is focused.")
        self.pause_previews = Adw.SwitchRow(
            title="Pause previews when ReRDP is not focused",
            subtitle="Off keeps thumbnails updating while you work in another window.")
        self.pause_previews.set_active(settings.load()["preview_pause_focus"])
        self.pause_previews.connect("notify::active", self.on_preview_pause)
        self.pause_previews.add_suffix(hint("Stops thumbnail refreshes while another window is focused."))
        previews.add(self.pause_previews)
        self.preview_rate = Adw.ComboRow(
            title="Refresh every",
            model=Gtk.StringList.new(["2 seconds", "3 seconds", "5 seconds", "10 seconds"]))
        rates = [2, 3, 5, 10]
        self.preview_rate.set_selected(rates.index(settings.load()["preview_interval"]))
        self.preview_rate.connect("notify::selected", self.on_preview_rate)
        self.preview_rate.add_suffix(hint("How often session thumbnails update."))
        previews.add(self.preview_rate)
        pages["Other"].add(previews)
        logs = Adw.PreferencesGroup(title="Troubleshooting")
        self.logs = Adw.SwitchRow(
            title="Save logs",
            subtitle=f"On by default and always active while Send anonymous diagnostics is on. Logs are saved in {client.LOG_DIR}. "
                     "Stop and relaunch after enabling: session.log is created at launch and viewer.log is appended.")
        self.logs.set_active(settings.load()["save_logs"])
        self.logs.connect("notify::active", self.on_logs)
        self.logs.add_suffix(hint("Writes session, viewer and app diagnostics under the log folder. On by default."))
        logs.add(self.logs)
        folder = Adw.ActionRow(title="Log folder", subtitle=client.LOG_DIR)
        open_logs = Gtk.Button(label="Open", valign=Gtk.Align.CENTER)
        open_logs.connect("clicked", self.on_open_logs)
        folder.add_suffix(open_logs)
        logs.add(folder)
        logrow = Adw.ActionRow(title="Copy logs", subtitle="Recent session logs, for a bug report")
        copy_logs = Gtk.Button(label="Copy", valign=Gtk.Align.CENTER)
        copy_logs.connect("clicked", self.on_copy_logs)
        logrow.add_suffix(copy_logs)
        logs.add(logrow)
        self.alias_row = Adw.ActionRow(
            title="Your log name",
            subtitle=f"{log_alias.current()} · fixed for this computer")
        self.alias_row.set_subtitle_selectable(True)
        alias_copy = Gtk.Button(label="Copy", valign=Gtk.Align.CENTER)
        alias_copy.connect("clicked", self.on_copy_alias)
        self.alias_row.add_suffix(alias_copy)
        alias_change = Gtk.Button(label="Change...", valign=Gtk.Align.CENTER)
        alias_change.connect("clicked", self.on_change_alias)
        self.alias_row.add_suffix(alias_change)
        logs.add(self.alias_row)
        self.anon = Adw.SwitchRow(
            title="Send anonymous diagnostics",
            subtitle="Off until you allow it on first launch. Every 10 minutes and on an error, each running "
                     "session uploads the last 200 KB of its logs plus an anonymous ID for this computer for user and active-use "
                     "counts. Sent to a fixed address, never Discord. User names, home paths, IDs, UUIDs, emails "
                     "and IP addresses are removed first.")
        self.anon.set_active(settings.load()["webhook"]["logs_enabled"])
        self.anon.connect("notify::active", self.on_anonymous)
        logs.add(self.anon)
        pages["Other"].add(logs)
        behavior = Adw.PreferencesGroup(title="Windows and sessions")
        self.keep_tray = Adw.SwitchRow(
            title="Close to tray",
            subtitle="Closing the window keeps ReRDP running in the background. Launch ReRDP again from your apps menu "
                     "to reopen it. On GNOME without a tray extension there is no tray icon.")
        self.keep_tray.set_active(settings.load().get("close_to_tray", False))
        self.keep_tray.connect("notify::active", lambda r, _p: self.save_setting("close_to_tray", r.get_active()))
        behavior.add(self.keep_tray)
        self.welcome_switch = Adw.SwitchRow(
            title="Show welcome screen",
            subtitle="Off skips the Getting started guide on launch. The changelog still shows after updates. "
                     "The licence and diagnostics prompt still appear on a fresh install.")
        self.welcome_switch.set_active(settings.load().get("show_welcome", True))
        self.welcome_switch.connect("notify::active", lambda r, _p: self.save_setting("show_welcome", r.get_active()))
        behavior.add(self.welcome_switch)
        self.block_notify = Adw.SwitchRow(
            title="Block desktop notifications in sessions",
            subtitle="Suppresses desktop popups such as update notifications inside each session. "
                     "Applies from the next session start.")
        self.block_notify.set_active(settings.load().get("block_notifications", False))
        self.block_notify.connect("notify::active", lambda r, _p: self.save_setting("block_notifications", r.get_active()))
        behavior.add(self.block_notify)
        pages["Other"].add(behavior)

        self.contact_files = []
        contact = Adw.PreferencesGroup(
            title="Contact me",
            description="DM me on Discord @mikikraw..\n\nOr\ncontact me using this form:")
        self.contact_type = Adw.ComboRow(
            title="What it is about",
            model=Gtk.StringList.new(["Bug report", "Update idea", "Other"]))
        self.contact_type.connect("notify::selected", lambda *_: self.on_contact_type())
        contact.add(self.contact_type)
        self.contact_discord = Adw.EntryRow(title="Your Discord username")
        contact.add(self.contact_discord)
        detail_label = Gtk.Label(label="Type more", xalign=0)
        detail_label.add_css_class("heading")
        self.contact_detail = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                           top_margin=8, bottom_margin=8,
                                           left_margin=10, right_margin=10)
        detail_scroll = Gtk.ScrolledWindow(min_content_height=110, max_content_height=170,
                                           hscrollbar_policy=Gtk.PolicyType.NEVER)
        detail_scroll.add_css_class("card")
        detail_scroll.set_child(self.contact_detail)
        detail_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                              margin_top=8, margin_bottom=8)
        detail_box.append(detail_label)
        detail_box.append(detail_scroll)
        contact.add(detail_box)
        self.contact_logs = Adw.SwitchRow(
            title="Include latest logs",
            subtitle="Attach the most recent session log bundle. User names, paths, emails and tokens are removed.")
        self.contact_logs.set_active(False)
        contact.add(self.contact_logs)
        self.on_contact_type()
        attach_row = Adw.ActionRow(
            title="Add files",
            subtitle="Images or text only: PNG, JPG, WebP, GIF, TXT, LOG, JSON. Max 3 files, 2 MB each.")
        attach_button = Gtk.Button(label="Add files...", valign=Gtk.Align.CENTER)
        attach_button.connect("clicked", self.on_contact_add_files)
        attach_row.add_suffix(attach_button)
        contact.add(attach_row)
        self.contact_files_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                                         margin_start=12, margin_end=12, margin_top=4, margin_bottom=8)
        self.refresh_contact_files()
        contact.add(self.contact_files_box)
        self.contact_alias = Adw.SwitchRow(
            title="Include your periodic log username",
            subtitle=f"Shows {log_alias.current()} with your message. Default is yes.")
        self.contact_alias.set_active(True)
        contact.add(self.contact_alias)
        self.contact_anon = Adw.SwitchRow(
            title="Anonymous",
            subtitle="On hides and removes your Discord username. No personal info is sent; you will not get a reply.")
        self.contact_anon.set_active(False)
        self.contact_anon.connect("notify::active", self.on_contact_anon)
        contact.add(self.contact_anon)
        self.on_contact_anon(self.contact_anon, None)
        self.contact_status = Gtk.Label(label="", xalign=0, wrap=True)
        self.contact_status.add_css_class("dim")
        contact.add(self.contact_status)
        send_button = Gtk.Button(label="Send", halign=Gtk.Align.START)
        send_button.add_css_class("suggested-action")
        send_button.connect("clicked", self.on_contact_send)
        send_box = Gtk.Box(margin_start=12, margin_end=12, margin_top=4, margin_bottom=12)
        send_box.append(send_button)
        contact.add(send_box)
        pages["Contact me"].add(contact)

        cam = camera.status()
        inp = Adw.PreferencesGroup(title="Camera and pointer")
        self.cam_row = Adw.ActionRow(
            title="Continuous camera movement",
            subtitle=("Active - bundled TigerVNC in use." if cam["active"] else
                      "Official TigerVNC chosen at install." if camera.preference() == "official" else
                      "Unavailable - using the system TigerVNC."))
        self.cam_row.add_suffix(Gtk.Image.new_from_icon_name(
            "object-select-symbolic" if cam["active"] else "dialog-warning-symbolic"))
        inp.add(self.cam_row)
        self.build_row = Adw.ComboRow(title="TigerVNC build",
                                      model=Gtk.StringList.new(["Patched (recommended)", "Official"]))
        self.build_row.set_selected(0 if camera.preference() == "patched" else 1)
        self.build_row.connect("notify::selected", self.on_camera_choice)
        inp.add(self.build_row)
        check = Adw.ActionRow(title="Check installation",
                              subtitle="Runs the bundled programs to see whether they work here")
        check_button = Gtk.Button(label="Check", valign=Gtk.Align.CENTER)
        check_button.connect("clicked", self.on_check_camera)
        check.add_suffix(check_button)
        inp.add(check)
        pages["Drivers & graphics"].add(inp)
        new_gfx = Adw.PreferencesGroup(
            title="Defaults for new sessions",
            description="The renderer a newly created session starts with. "
                        "Existing sessions keep their own choice.")
        nodes = client.render_nodes()
        server_nodes = list(nodes)
        self._default_modes = ["off", "auto"] + [path for path, _label in server_nodes]
        labels = ["Software (stable)", "GPU: automatic (default)"] + [f"GPU: {label}" for _p, label in server_nodes]
        self.default_gpu_row = Adw.ComboRow(title="Default graphics", model=Gtk.StringList.new(labels))
        saved_mode = settings.load()["defaults"].get("gpu", "auto")
        self.default_gpu_row.set_selected(
            self._default_modes.index(saved_mode) if saved_mode in self._default_modes else 1)
        self.default_gpu_row.connect("notify::selected", self.on_default_gpu)
        self.default_gpu_row.add_suffix(hint("Default renderer for new sessions. Existing sessions keep their own choice."))
        new_gfx.add(self.default_gpu_row)
        pages["Drivers & graphics"].add(new_gfx)
        note = Adw.PreferencesGroup(
            title="Per-session graphics",
            description="Each session chooses its own renderer - Software, automatic, or a specific GPU - in that "
                        "session's settings, and that choice decides what games inside it use.")
        note.add(Adw.ActionRow(title="Where to change it", subtitle="Session card → gear icon → Graphics"))
        pages["Drivers & graphics"].add(note)
        game_box = Adw.PreferencesGroup(title="Games")
        nodes = client.render_nodes()
        game_modes, game_labels = client.game_gpu_choices(nodes)
        self.default_game = Adw.ComboRow(
            title="Default game GPU",
            subtitle="Vulkan games use this GPU. Applies to new sessions. Recommended is picked for this computer.",
            model=Gtk.StringList.new(game_labels))
        saved_game = defaults.get("game_gpu", "auto")
        self.default_game.set_selected(game_modes.index(saved_game) if saved_game in game_modes else 0)
        self.default_game.connect(
            "notify::selected",
            lambda r, _p: self.save_default("game_gpu", game_modes[r.get_selected()]))
        self.default_game.add_suffix(hint("Default Vulkan GPU for new sessions."))
        game_box.add(self.default_game)
        pages["Drivers & graphics"].add(game_box)
        nvidia_box = Adw.PreferencesGroup(title="NVIDIA (experimental, Cordial only)")
        self.nvidia_fast = Adw.SwitchRow(
            title="Cordial NVIDIA FPS boost",
            subtitle="Very experimental. Can raise FPS when Cordial runs on an NVIDIA GPU. "
                     "Does nothing for Sober or other apps. Applies from the next session start.")
        self.nvidia_fast.set_active(settings.load()["nvidia_fast_present"])
        self.nvidia_fast.connect("notify::active", self.on_nvidia_fast)
        if not any("(nvidia)" in label for _path, label in nodes):
            self.nvidia_fast.set_sensitive(False)
            self.nvidia_fast.set_subtitle("No NVIDIA GPU with NVIDIA's own driver detected.")
        self.nvidia_fast.add_suffix(hint("Only for Cordial on NVIDIA. Off by default."))
        nvidia_box.add(self.nvidia_fast)
        pages["Drivers & graphics"].add(nvidia_box)
        render_box = Adw.PreferencesGroup(title="AMD")
        render_modes = ("auto", "software", "hardware")
        self.default_render = Adw.ComboRow(
            title="Cordial rendering",
            subtitle="Software (lavapipe) fixes AMD startup crashes, but it is slower. "
                     "Auto retries with software only when Cordial crashes at launch.")
        self.default_render.set_model(Gtk.StringList.new([
            "Auto (retry with software if it crashes)",
            "Software (lavapipe)",
            "Hardware only"]))
        saved_render = defaults.get("render", "auto")
        self.default_render.set_selected(render_modes.index(saved_render) if saved_render in render_modes else 0)
        self.default_render.connect(
            "notify::selected",
            lambda r, _p: self.save_default("render", render_modes[r.get_selected()]))
        if not client.discrete_amd():
            self.default_render.set_sensitive(False)
            self.default_render.set_subtitle("No AMD GPU detected.")
        self.default_render.add_suffix(hint("Software avoids the AMD startup crash but is slower. Auto retries only after a crash."))
        render_box.add(self.default_render)
        pages["Drivers & graphics"].add(render_box)
        managed = paths.package_managed()
        up = Adw.PreferencesGroup(
            title="Updates",
            description=("ReRDP was installed by your package manager. Update it with your system package manager."
                         if managed else "Sessions, accounts and settings are kept. "
                                         "Running sessions are not interrupted."))
        check_row = Adw.ActionRow(
            title="Check for a newer release",
            subtitle=f"Looks at github.com/{updates.REPO} and opens the release page when one is newer")
        check = Gtk.Button(label="Check now", valign=Gtk.Align.CENTER)
        check.connect("clicked", self.on_check_updates)
        check_row.add_suffix(check)
        check_row.add_suffix(hint("ReRDP also checks once when it starts and only speaks up when a "
                                  "newer release exists."))
        up.add(check_row)
        if not managed:
            row = Adw.ActionRow(title="Update from a file",
                                subtitle="Choose a ReRDP release archive (.tar.xz or .tar.gz)")
            choose = Gtk.Button(label="Choose file…", valign=Gtk.Align.CENTER)
            choose.connect("clicked", self.on_choose)
            row.add_suffix(choose)
            up.add(row)
            if os.path.exists(os.path.join(paths.LIB, "previous")):
                rollback_row = Adw.ActionRow(title="Go back to the previous version")
                rollback = Gtk.Button(label="Roll back", valign=Gtk.Align.CENTER)
                rollback.connect("clicked", self.on_rollback)
                rollback_row.add_suffix(rollback)
                up.add(rollback_row)
        pages["Other"].add(up)
        about = Adw.PreferencesGroup(title="About")
        about.add(Adw.ActionRow(title=f"ReRDP {__display_version__}",
                                subtitle="Independent Linux desktops. One account per session."))
        pages["Info"].add(about)
        guide = Adw.PreferencesGroup(title="Getting started")
        guide_row = Adw.ActionRow(title="Set up Cordial, Roblox and Revo",
                                  subtitle="Open the step-by-step guide")
        guide_button = Gtk.Button(label="Open", valign=Gtk.Align.CENTER)
        guide_button.connect("clicked", lambda *_: show_guide(self.win))
        guide_row.add_suffix(guide_button)
        guide.add(guide_row)
        pages["Info"].add(guide)

        license_box = Adw.PreferencesGroup(title="License")
        license_box.add(Adw.ActionRow(title="PolyForm Noncommercial License 1.0.0",
                                      subtitle="ReRDP is licensed under the PolyForm Noncommercial License 1.0.0."))
        link_row = Adw.ActionRow(title="Official license text")
        link = Gtk.LinkButton(uri="https://polyformproject.org/licenses/noncommercial/1.0.0",
                              label="Open", valign=Gtk.Align.CENTER)
        link_row.add_suffix(link)
        license_box.add(link_row)
        license_box.add(Adw.ActionRow(
            title="Bundled TigerVNC",
            subtitle="TigerVNC is GPL-licensed. Source patches and notices are included in data/camera."))
        pages["License"].add(license_box)
        credits_box = Adw.PreferencesGroup(title="Credits", description="Thank you to everyone who helped.")
        for name, role in (("Liam", "Creator of Revolution Macro"),
                           ("Pringle", "Development Help"), ("Umut", "Development Help"),
                           ("ataddyjourney", "Development Help"),
                           ("Vicious", "tester"), ("Wtbking", "tester"), ("s1-4r", "tester")):
            credits_box.add(Adw.ActionRow(title=name, subtitle=role))
        pages["Credits"].add(credits_box)
        self.webhook = WebhookSettings(win, pages["Webhook"])
    def present(self):
        self.d.present(self.win)

    def refresh_camera_row(self):
        cam = camera.status()
        self.cam_row.set_subtitle(
            "Active - bundled TigerVNC in use." if cam["active"] else
            "Official TigerVNC chosen." if camera.preference() == "official" else
            "Unavailable - using the system TigerVNC.")

    def on_camera_choice(self, row, _p):
        mode = ("patched", "official")[row.get_selected()]
        try:
            client.set_tigervnc_choice(mode)
        except client.HelperFailed as e:
            alert(self.win, "Could not save the choice", str(e))
            return
        camera._cache = None
        self.refresh_camera_row()
        self.win.toast_msg("Saved. Applies from the next session start.")

    def on_check_camera(self, *_):
        info = camera.integrity()
        state = ("active" if info["xvnc"] and info["viewer"] else
                 "NOT usable - sessions fall back to the system TigerVNC")
        alert(self.win, "Installation check",
              f"Choice: {info['choice']}\n"
              f"Build: {info['folder'] or 'none for this system'}\n"
              f"Xvnc: {'ok' if info['xvnc'] else 'did not start'}\n"
              f"vncviewer: {'ok' if info['viewer'] else 'did not start'}\n"
              f"Size: {info['size'] // 1024} KiB\n"
              f"Camera fix: {state}")

    def on_anonymous(self, row, _p):
        st = settings.load()
        st["webhook"] = webhook.config({**st["webhook"], "logs_enabled": row.get_active()})
        settings.save(st)
        if row.get_active():
            run_async(webhook.ensure_monitor, lambda *_: None)
        else:
            report.clear_pending()

    def on_copy_alias(self, *_):
        display = Gdk.Display.get_default()
        if display:
            display.get_clipboard().set(log_alias.current())
            self.win.toast_msg("Log name copied.")

    def save_setting(self, key, value):
        state = settings.load()
        state[key] = value
        settings.save(state)
        if key == "close_to_tray" and value and self.win:
            app = self.win.get_application()
            if app:
                app.ensure_tray()

    def on_change_alias(self, *_):
        dialog, header, page = form_dialog("Change log name", width=520)
        close = Gtk.Button(label="Cancel")
        close.connect("clicked", lambda *_: dialog.close())
        header.pack_start(close)
        submit = Gtk.Button(label="Change name")
        submit.add_css_class("suggested-action")
        header.pack_end(submit)
        group = Adw.PreferencesGroup(
            title="Choose a new log name",
            description="The name is checked automatically and stored on the ReRDP server. "
                        "New name: 4 to 64 letters, letters only. You can change it once every 15 minutes.")
        name = Adw.EntryRow(title="New log name")
        group.add(name)
        page.add(group)
        error = Gtk.Label(wrap=True, xalign=0, margin_start=18, margin_end=18)
        error.add_css_class("error-text")
        err_group = Adw.PreferencesGroup()
        err_group.set_visible(False)
        err_group.add(error)
        page.add(err_group)

        def done(result, err):
            if err:
                submit.set_sensitive(True)
                error.set_label(str(err))
                err_group.set_visible(True)
                return
            self.alias_row.set_subtitle(f"{result} · fixed for this computer")
            self.win.toast_msg(f"Log name changed to {result}.")
            dialog.close()

        def run(*_):
            try:
                new_name = name.get_text().strip()
                if not re.fullmatch(r"[A-Za-z]{4,64}", new_name):
                    raise ValueError("new log name must be 4 to 64 letters only")
            except ValueError as exc:
                error.set_label(str(exc))
                err_group.set_visible(True)
                return
            submit.set_sensitive(False)
            run_async(lambda: report.rename_alias(new_name), done)
        submit.connect("clicked", run)
        dialog.present(self.win)

    def on_contact_type(self):
        bug = self.contact_type.get_selected() == 0
        if bug:
            self.contact_logs.set_active(True)
        self.contact_logs.set_sensitive(not bug)

    def on_contact_anon(self, row, _p):
        anonymous = row.get_active()
        self.contact_discord.set_sensitive(not anonymous)
        if anonymous:
            self.contact_discord.set_text("")
        self.contact_discord.set_title("Your Discord username"
                                       if not anonymous else "Your Discord username (not sent while anonymous)")

    def refresh_contact_files(self):
        while (child := self.contact_files_box.get_first_child()) is not None:
            self.contact_files_box.remove(child)
        heading = Gtk.Label(label="Included files", xalign=0)
        heading.add_css_class("heading")
        self.contact_files_box.append(heading)
        if not self.contact_files:
            label = Gtk.Label(label="No files attached", xalign=0, wrap=True)
            label.add_css_class("dim")
            self.contact_files_box.append(label)
            return
        for index, (name, blob) in enumerate(list(self.contact_files)):
            row = Gtk.Box(spacing=8)
            label = Gtk.Label(label=f"{name} ({len(blob) // 1024} KB)", xalign=0, hexpand=True)
            label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            remove = Gtk.Button(label="Remove")
            remove.connect("clicked", lambda _b, i=index: self.remove_contact_file(i))
            row.append(label)
            row.append(remove)
            self.contact_files_box.append(row)

    def remove_contact_file(self, index):
        if 0 <= index < len(self.contact_files):
            del self.contact_files[index]
        self.refresh_contact_files()

    def on_contact_add_files(self, *_):
        if len(self.contact_files) >= report.CONTACT_MAX_FILES:
            alert(self.win, "Too many files", "Attach at most 3 files.")
            return
        flt = Gtk.FileFilter()
        flt.set_name("Safe images and text")
        for ext in sorted(report.CONTACT_SAFE_EXT):
            flt.add_pattern("*" + ext)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(flt)
        dlg = Gtk.FileDialog(title="Attach files", filters=filters)

        def chosen(d, res):
            try:
                model = d.open_multiple_finish(res)
            except GLib.Error:
                return
            for i in range(model.get_n_items()):
                if len(self.contact_files) >= report.CONTACT_MAX_FILES:
                    alert(self.win, "Too many files", "Attach at most 3 files.")
                    break
                item = model.get_item(i)
                path = item.get_path() if item else None
                if not path:
                    continue
                try:
                    with open(path, "rb") as stream:
                        data = stream.read(report.CONTACT_MAX_FILE + 1)
                    safe, blob = report.contact_attachment(path, data)
                except (OSError, ValueError) as e:
                    alert(self.win, "Could not attach file", str(e))
                    continue
                self.contact_files.append((safe, blob))
            self.refresh_contact_files()
        dlg.open_multiple(self.win, None, chosen)

    def on_contact_send(self, *_):
        kind = ("bug", "idea", "other")[self.contact_type.get_selected()]
        anon = self.contact_anon.get_active()
        discord = self.contact_discord.get_text().strip()
        buf = self.contact_detail.get_buffer()
        detail = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False).strip()
        if not anon and not discord:
            alert(self.win, "Discord username needed", "Enter your Discord username so I can reply, or turn on Anonymous.")
            return
        if not detail and not self.contact_files:
            alert(self.win, "More info needed", "Describe what happened or attach a screenshot.")
            return
        subject = (detail.splitlines()[0].strip()[:80] if detail else "") or ("Bug report" if kind == "bug" else "Update idea" if kind == "idea" else "Other")
        include_alias = self.contact_alias.get_active()
        include_logs = self.contact_logs.get_active() or kind == "bug"
        files = list(self.contact_files)
        self.contact_status.set_label("Sending...")

        def task():
            user = ""
            if include_logs:
                try:
                    sessions = client.sessions()
                    running = [s for s in sessions if s.get("running")]
                    chosen = (running or sessions)
                    user = chosen[0]["username"] if chosen else ""
                except Exception:
                    user = ""
            return report.send_contact(kind, subject, detail, discord, anon,
                                       include_alias, include_logs, user, files)

        def done(result, err):
            if err:
                self.contact_status.set_label("Could not send: " + str(err))
                alert(self.win, "Could not send message", str(err))
                return
            if result is None or getattr(result, "status", "") != "ok":
                text = "The server did not accept the message. Try again later."
                self.contact_status.set_label("Could not send. " + text)
                alert(self.win, "Could not send message", text)
                return
            self.contact_status.set_label("Sent. Thank you!")
            self.contact_detail.get_buffer().set_text("")
            self.contact_discord.set_text("")
            self.contact_files = []
            self.refresh_contact_files()
            alert(self.win, "Message sent", "Thanks! I will reply on Discord if you included your username."
                  if not anon else "Thanks! Your anonymous message was sent.")
        run_async(task, done)

    def on_copy_logs(self, *_):
        try:
            text = client.collect_logs()
        except client.HelperFailed as e:
            alert(self.win, "Could not collect logs", str(e))
            return
        cb = self.win.get_clipboard()
        try:
            if hasattr(cb, "set_text"):
                cb.set_text(text)
            else:
                cb.set(text)
        except Exception as e:
            alert(self.win, "Could not copy the logs", str(e))
            return
        self.win.toast_msg("Logs copied to the clipboard.")

    def on_short(self, row, _p):
        st = settings.load()
        st["allow_short_passwords"] = row.get_active()
        settings.save(st)

    def on_auto_restart(self, row, _p):
        st = settings.load()
        st["auto_restart"] = row.get_active()
        settings.save(st)

    def on_revo_f1(self, row, _p):
        st = settings.load()
        st["revo_f1_after_restart"] = row.get_active()
        settings.save(st)

    def on_nvidia_fast(self, row, _p):
        if not row.get_active():
            self.save_setting("nvidia_fast_present", False)
            return
        if settings.load()["nvidia_fast_present"]:
            return

        def accept():
            self.save_setting("nvidia_fast_present", True)
            row.set_active(True)
        row.set_active(False)                    # stays off unless the warning is accepted
        confirm(self.d, "Turn on the Cordial NVIDIA FPS boost?",
                "This is very experimental and only works with Cordial on an NVIDIA GPU.\n\n"
                "It loads a small ReRDP library into Cordial while Roblox runs. Roblox's anti-cheat might react to that, "
                "and your account could be kicked or banned. Cordial could also crash or show graphics glitches.\n\n"
                "Only use it with a throwaway Roblox account. You can turn it off here at any time.",
                "Turn on anyway", accept)

    def on_theme_category(self, row, _pspec):
        if self._updating_theme_controls:
            return
        current = settings.load().get("theme", "slate")
        self._theme_keys = list(BASIC_THEMES if row.get_selected() == 0 else GRADIENT_THEMES)
        chosen = current if current in self._theme_keys else self._theme_keys[0]
        self._updating_theme_controls = True
        self.theme_choice.set_model(Gtk.StringList.new([THEMES[k][0] for k in self._theme_keys]))
        self.theme_choice.set_selected(self._theme_keys.index(chosen))
        self._updating_theme_controls = False
        if chosen != current:
            self.apply_theme_choice(chosen)

    def on_theme_selected(self, row, _pspec):
        if self._updating_theme_controls or row.get_selected() >= len(self._theme_keys):
            return
        self.apply_theme_choice(self._theme_keys[row.get_selected()])

    def apply_theme_choice(self, key):
        st = settings.load()
        st["theme"] = key
        settings.save(st)
        self.win.get_application().apply_theme(key)

    def on_default_autostart(self, app_id, row, wait):
        wait.set_sensitive(row.get_active())
        st = settings.load()
        st["defaults"]["autostart"][app_id]["enabled"] = row.get_active()
        settings.save(st)

    def on_default_delay(self, app_id, row):
        st = settings.load()
        st["defaults"]["autostart"][app_id]["delay"] = int(row.get_value())
        settings.save(st)

    def save_default(self, key, value):
        st = settings.load()
        st["defaults"][key] = value
        settings.save(st)

    def on_check_updates(self, *_):
        run_async(updates.latest, self.win.show_update_result)

    def on_default_gpu(self, row, _p):
        st = settings.load()
        st["defaults"]["gpu"] = self._default_modes[row.get_selected()]
        settings.save(st)

    def on_preview_pause(self, row, _p):
        st = settings.load()
        st["preview_pause_focus"] = row.get_active()
        settings.save(st)
        self.win.apply_preview_settings()

    def on_preview_rate(self, row, _p):
        st = settings.load()
        st["preview_interval"] = (2, 3, 5, 10)[row.get_selected()]
        settings.save(st)
        self.win.apply_preview_settings()

    def on_logs(self, row, _p):
        st = settings.load()
        st["save_logs"] = row.get_active()
        settings.save(st)

    def on_open_logs(self, *_):
        if not os.path.isdir(client.LOG_DIR):
            alert(self.d, "No logs yet", "Turn on Save logs, then start a session. "
                                         "The folder is created when the first log is saved.")
            return
        try:
            Gio.AppInfo.launch_default_for_uri("file://" + client.LOG_DIR, None)
        except GLib.Error as e:
            alert(self.d, "Could not open the folder", str(e))

    def on_choose(self, *_):
        flt = Gtk.FileFilter()
        flt.set_name("ReRDP archives")
        for pat in ("*.tar.gz", "*.tgz", "*.tar.xz", "*.tar"):
            flt.add_pattern(pat)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(flt)
        dlg = Gtk.FileDialog(title="Choose the ReRDP update", filters=filters)

        def chosen(d, res):
            try:
                f = d.open_finish(res)
            except GLib.Error:
                return
            self.start_update(f.get_path())
        dlg.open(self.win, None, chosen)

    def start_update(self, path):
        confirm(self.d, "Update ReRDP?", f"Install the update from {os.path.basename(path)}. Your sessions, accounts and "
                "settings are kept and running sessions are not interrupted. You will be asked to approve it.", "Update",
                lambda: self.do_update(path), destructive=False)

    def do_update(self, path):
        self.win.toast_msg("Updating…")

        def done(res, err):
            if err:
                alert(self.d, "Update failed", str(err))
            elif res.get("missing"):
                alert(self.d, f"Updated to {res['version']}, but something is missing",
                      "This update needs packages that the in-app updater cannot install:\n\n"
                      + "\n".join("  - " + n for n in res["missing"])
                      + "\n\nRun the terminal installer (./install.sh from the extracted release) "
                        "to install them. Until then, features that need them stay disabled.")
            else:
                d = Adw.AlertDialog.new(f"Updated to {res['version']}",
                                        "Restart ReRDP to use the new version. Your sessions keep running.")
                d.add_response("later", "Later")
                d.add_response("now", "Restart now")
                d.set_response_appearance("now", Adw.ResponseAppearance.SUGGESTED)
                d.connect("response", lambda _d, r: restart() if r == "now" else None)
                d.present(self.d)
        run_async(lambda: client.update(path), done)

    def on_rollback(self, *_):
        confirm(self.d, "Go back to the previous version?", "Sessions, accounts and settings are kept.", "Roll back",
                lambda: run_async(client.rollback,
                                  lambda r, e: alert(self.d, "Rollback failed", str(e)) if e else restart()),
                destructive=False)


def restart():
    exe = paths.BIN if os.path.exists(paths.BIN) else None
    subprocess.Popen([exe] if exe else [sys.executable, "-m", "rerdp"], start_new_session=True)
    app = Gio.Application.get_default()
    if getattr(app, "win", None):
        app.win._allow_quit = True
    app.quit()


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="ReRDP", default_width=1100, default_height=730)
        self.add_css_class("rerdp-window")
        self.busy = set()
        self._viewers = {}
        self._hiding_viewers = set()
        self._prev = {}
        self._recovery = recovery.Policy()
        self._sig = None
        self._refreshing = False
        self._cpu_sample = None
        self._cards = {}
        self._previews = {}
        self._preview_buttons = {}
        self._idle_hints = {}
        self._preview_pending = set()
        self._preview_off = set()
        self._previews_hidden = False
        self._preview_generation = 0
        self._closed = False
        self._allow_quit = False
        self._sessions = {}
        self._order = []
        self._dragging_user = None
        self.dialog = None
        self._base_title = "ReRDP Demo" if os.environ.get("RERDP_DEMO") == "1" else "ReRDP"

        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(
            title=self._base_title,
            subtitle=__display_version__))
        add = Gtk.Button(label="New session")
        add.set_tooltip_text("Create session")
        add.add_css_class("suggested-action")
        add.connect("clicked", self.on_create)
        header.pack_start(add)
        settings_button = Gtk.Button(label="Settings")
        settings_button.set_tooltip_text("Settings (Ctrl+,)")
        settings_button.connect("clicked", lambda *_: app.on_settings())
        header.pack_end(settings_button)
        menu = Gio.Menu()
        menu.append("New session", "app.new-session")
        menu.append("Refresh", "app.refresh")
        menu.append("Settings", "app.settings")
        menu.append("Keyboard shortcuts", "app.shortcuts")
        menu.append("Quit", "app.quit")
        menu_button = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu")
        header.pack_end(menu_button)
        view.add_top_bar(header)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16,
                            margin_start=24, margin_end=24, margin_top=22, margin_bottom=14)
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        page_title = Gtk.Label(label="Your sessions", xalign=0)
        page_title.add_css_class("page-title")
        self.usage_label = Gtk.Label(label="All sessions · CPU, · RAM 0 MB · GPU, · VRAM", xalign=0)
        self.usage_label.add_css_class("usage-line")
        self.usage_label.set_tooltip_text(
            "Combined usage for all managed session accounts. CPU is a short interval estimate; "
            "RAM is the private memory of their processes; libraries shared between processes are not counted; "
            "GPU is the busiest GPU and VRAM is used out of total video memory.")
        titles.append(page_title)
        titles.append(self.usage_label)
        title_row.append(titles)
        self.preview_btn = Gtk.Button(label="Hide previews")
        self.preview_btn.connect("clicked", self.on_toggle_previews)
        title_row.append(self.preview_btn)
        content.append(title_row)

        self.stack = Gtk.Stack()
        self.empty = Adw.StatusPage(title="No sessions yet", icon_name="computer-symbolic",
                                    description="Create a session to get a separate desktop with its own account.",
                                    vexpand=True)
        create = Gtk.Button(label="Create session", halign=Gtk.Align.CENTER)
        create.add_css_class("suggested-action")
        create.connect("clicked", self.on_create)
        empty_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        empty_box.append(create)
        hint = Gtk.Label(label="Ctrl+N also creates a session")
        hint.add_css_class("dim")
        empty_box.append(hint)
        self.empty.set_child(empty_box)
        # Fixed-width cards in a grid that reflows by window width.
        self.list = Gtk.Grid(column_spacing=16, row_spacing=16, valign=Gtk.Align.START,
                             halign=Gtk.Align.START, hexpand=True)
        self.list.add_css_class("session-grid")
        self._columns = 0
        self.list.set_margin_start(20)
        self.list.set_margin_end(20)
        self.list.set_margin_top(6)
        self.list.set_margin_bottom(18)
        # EXTERNAL lets the viewport shrink before the grid reflows, without a scrollbar.
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.EXTERNAL)
        scroll.set_child(self.list)
        self.scroll = scroll
        self.stack.add_named(self.empty, "empty")
        self.stack.add_named(scroll, "list")
        content.append(self.stack)

        footer = Gtk.Box(spacing=8, margin_start=24, margin_end=24, margin_top=10, margin_bottom=14)
        self.hide_all_btn = Gtk.Button(label="Hide all windows")
        self.hide_all_btn.connect("clicked", lambda *_: self.on_windows_all(False))
        self.show_all_btn = Gtk.Button(label="Show all windows")
        self.show_all_btn.connect("clicked", lambda *_: self.on_windows_all(True))
        self.restart_all_btn = Gtk.Button(label="Restart all", sensitive=False)
        self.restart_all_btn.connect("clicked", self.on_restart_all)
        self.stop_all_btn = Gtk.Button(label="Stop all", sensitive=False)
        self.stop_all_btn.connect("clicked", self.on_stop_all)
        self.start_all_btn = Gtk.Button(label="Start all", sensitive=False)
        self.start_all_btn.add_css_class("suggested-action")
        self.start_all_btn.connect("clicked", self.on_start_all)
        for widget in (self.hide_all_btn, self.show_all_btn, Gtk.Box(hexpand=True),
                       self.restart_all_btn, self.stop_all_btn, self.start_all_btn):
            footer.append(widget)
        content.append(Gtk.Separator())
        content.append(footer)
        self.toasts = Adw.ToastOverlay()
        self.toasts.set_child(content)
        view.set_content(self.toasts)
        self.set_content(view)

        self._refresh_source = GLib.timeout_add_seconds(1, lambda: self.refresh() or not self._closed)
        self._revo_source = GLib.timeout_add_seconds(5, self.refresh_revo)
        self._preview_interval = settings.load()["preview_interval"]
        self._preview_source = GLib.timeout_add_seconds(self._preview_interval, self.refresh_previews)
        self.connect("notify::is-active", lambda *_: self.refresh_previews())
        self.connect("close-request", self.on_close)
        self._layout_width = 0
        self.add_tick_callback(self.on_layout_tick)
        self.refresh(force=True)

    def show_update_result(self, result, err=None, quiet=False):
        tag, url = result or (None, None)
        if not tag:
            if not quiet:
                alert(self, "GitHub did not answer",
                      "The release check needs internet access, and GitHub limits how often it is asked. "
                      "Try again in a bit.")
            return
        if not updates.newer(tag, __display_version__):
            if not quiet:
                alert(self, f"ReRDP {__display_version__} is up to date",
                      f"No newer release than {__display_version__} is published on GitHub.")
            return
        dialog = Adw.AlertDialog.new(
            f"ReRDP {tag} is available",
            "A newer release is published on GitHub. Updating keeps sessions, accounts and settings.")
        dialog.add_response("later", "Later")
        dialog.add_response("open", "Open GitHub")
        dialog.set_default_response("open")
        dialog.set_response_appearance("open", Adw.ResponseAppearance.SUGGESTED)
        dialog.connect("response",
                       lambda _d, response: Gtk.show_uri(self, url, 0)
                       if response == "open" and url else None)
        dialog.present(self)

    def toast_msg(self, text):
        if not self._closed:
            self.toasts.add_toast(Adw.Toast.new(text))

    def on_close(self, *_):
        if settings.load().get("close_to_tray", False) and not self._allow_quit:
            app = self.get_application()
            if app and app.ensure_tray():
                self.hide()
                return True
            alert(self, "Tray icon not available",
                  "No StatusNotifier tray watcher was found. Install or enable an AppIndicator extension "
                  "or turn off Close to tray. ReRDP will close normally this time.")
        self._closed = True
        self._preview_generation += 1
        for source in (self._refresh_source, self._preview_source, self._revo_source):
            GLib.source_remove(source)
        app = self.get_application()
        if app and getattr(app, "tray", None):
            app.tray.close()
        return False

    def on_create(self, *_):
        self.dialog = CreateDialog(self)
        self.dialog.present()

    def refresh(self, force=False):
        if self._closed or self._refreshing:
            return
        self._refreshing = True

        def load_state():
            sessions = client.sessions()
            gpu = client.gpu_usage()
            usage, self._cpu_sample = client.calculate_session_usage(
                sessions, previous=self._cpu_sample, gpu=gpu)
            usage["gpu"] = gpu
            fps = {s["username"]: diagnose.cordial_fps(s["username"])
                   for s in sessions if s.get("running")}
            return sessions, usage, fps

        def done(result, err):
            self._refreshing = False
            if self._closed:
                return
            if err or result is None:
                self.toast_msg(f"Could not refresh sessions: {err}")
                return
            sessions, usage, fps = result
            sessions = self.ordered_sessions(sessions)
            self._sessions = {s["username"]: s for s in sessions}
            active = sum(1 for s in sessions if s.get("running"))
            self.set_title(f"{self._base_title} - {active} active" if active else self._base_title)
            running = active > 0
            app = self.get_application()
            if running and app:
                app._had_sessions = True
            if getattr(self, "_last_running", False) and not running:
                portals.schedule_recovery()
            self._last_running = running
            self.usage_label.set_label(client.format_session_usage(usage))
            self.start_all_btn.set_sensitive(any(not s["running"] and s["username"] not in self.busy for s in sessions))
            self.stop_all_btn.set_sensitive(any(s["running"] and s["username"] not in self.busy for s in sessions))
            self.restart_all_btn.set_sensitive(self.stop_all_btn.get_sensitive())
            self.show_all_btn.set_sensitive(running)
            self.hide_all_btn.set_sensitive(any(self._is_viewer_open(s["username"]) for s in sessions))
            for session in sessions:
                session["runtime_seconds"] = usage["runtime_seconds"].get(session["username"])
                session["stats"] = (usage.get("per_session") or {}).get(session["username"], {})
                session["fps"] = fps.get(session["username"])
            recoveries = dict(self._recovery.update(
                sessions, settings.load()["auto_restart"], time.monotonic(), self.busy))
            for session in sessions:
                user = session["username"]
                if not session["running"]:
                    self._hiding_viewers.discard(user)
                if user in recoveries:
                    if recoveries[user]:
                        self.auto_restart_session(session)
                    else:
                        text = f"“{session['name']}” stopped again. Auto-restart limit reached (3 per 10 minutes)."
                        self.toast_msg(text)
                        webhook.notify_recovery(user, text, failed=True)
                elif self._prev.get(user) and not session["running"] and user not in self.busy:
                    self.toast_msg(f"“{session['name']}” ended on its own. Press Check on the session card "
                                   "to see problems and fixes.")
                self._prev[user] = session["running"]
            signature = [(s["username"], s["name"], s["desktop"], s["running"],
                          s["username"] in self.busy, self._is_viewer_open(s["username"]))
                         for s in sessions]
            if force or signature != self._sig:
                self._sig = signature
                self.rebuild(sessions)
            else:
                for session in sessions:
                    card = self._cards.get(session["username"])
                    if card:
                        card.refresh()
                        card.set_stats(session.get("stats"), session.get("runtime_seconds"),
                                       session.get("fps"))
            self.refresh_previews()
        run_async(load_state, done)

    def refresh_revo(self):
        if self._closed:
            return False
        for user, session in self._sessions.items():
            if not session.get("running"):
                continue
            card = self._cards.get(user)
            if card:
                card.set_revo(diagnose.current(user))
        return True

    def ordered_sessions(self, sessions):
        order = settings.load().get("session_order") or []
        rank = {name: index for index, name in enumerate(order)}
        return sorted(sessions, key=lambda s: (rank.get(s["username"], len(order)), s["username"]))

    def reorder_session(self, source, target):
        if source == target:
            return
        order = [u for u in getattr(self, "_order", list(self._sessions)) if u in self._sessions]
        if source not in order or target not in order:
            return
        order.remove(source)
        order.insert(order.index(target), source)
        state = settings.load()
        state["session_order"] = order
        settings.save(state)
        self._order = order
        self._dragging_user = None
        self.rebuild([self._sessions[u] for u in order if u in self._sessions])

    def rebuild(self, sessions):
        self._order = [s["username"] for s in sessions]
        self._previews = {}
        self._preview_buttons = {}
        self._idle_hints = {}
        self._cards = {}
        self._preview_generation += 1
        while (child := self.list.get_first_child()) is not None:
            self.list.remove(child)
        for session in sessions:
            card = SessionCard(self, session)
            card.set_stats(session.get("stats"), session.get("runtime_seconds"),
                           session.get("fps"))
            self._cards[session["username"]] = card
            self._previews[session["username"]] = (card.stack, card.picture)
            self._preview_buttons[session["username"]] = card.menu_button
            self._idle_hints[session["username"]] = card.hint
            card.animate_in()
        self.reflow_cards(force=True)
        GLib.idle_add(self.reflow_cards, True)
        self.stack.set_visible_child_name("list" if sessions else "empty")
        self.refresh_previews()
        GLib.idle_add(lambda: self.refresh_revo() and False)

    def reflow_cards(self, force=False):
        width = self.scroll.get_width() or self.get_width()
        card = next(iter(self._cards.values()), None)
        card_width = card.get_width() if card is not None and card.get_width() > 0 else 320
        step = max(card_width, 320) + 16
        columns = max(1, min(8, (width - 40 + 16) // step))
        if columns == self._columns and not force:
            return
        self._columns = columns
        for index, card in enumerate(self._cards.values()):
            if card.get_parent() is self.list:
                self.list.remove(card)
            self.list.attach(card, index % columns, index // columns, 1, 1)

    def on_layout_tick(self, _widget, _clock):
        width = self.scroll.get_width()
        if width != self._layout_width:
            self._layout_width = width
            self.reflow_cards()
        return not self._closed

    def refresh_previews(self, *_):
        if self._closed:
            return False
        dialog_open = bool(self.dialog and getattr(self.dialog, "d", None)
                           and self.dialog.d.get_mapped())
        pause = settings.load()["preview_pause_focus"]
        show = (self.is_active() or dialog_open or not pause) and not self._previews_hidden
        for user, card in self._cards.items():
            running = bool(self._sessions.get(user, {}).get("running"))
            enabled = show and running and user not in self._preview_off
            if not enabled:
                card.stack.set_visible_child_name("idle")
                hint = ("Session stopped" if not running else "Preview disabled" if user in self._preview_off
                        else "Previews hidden" if self._previews_hidden else "Preview paused")
                card.hint.set_label(hint)
                continue
            if user in self._preview_pending:
                continue
            self._preview_pending.add(user)
            threading.Thread(target=self.grab_preview, args=(user, self._preview_generation), daemon=True).start()
        return True

    def grab_preview(self, user, generation):
        try:
            frame, error = preview.grab(client.sock_path(user), timeout=4), ""
        except Exception as exc:
            frame, error = None, str(exc)
        GLib.idle_add(self.preview_done, user, generation, frame, error)

    def preview_done(self, user, generation, frame, error=""):
        self._preview_pending.discard(user)
        dialog_open = bool(self.dialog and getattr(self.dialog, "d", None)
                           and self.dialog.d.get_mapped())
        if (self._closed or generation != self._preview_generation or not (self.is_active() or dialog_open)
                or self._previews_hidden or user in self._preview_off
                or not self._sessions.get(user, {}).get("running")):
            return False
        card = self._cards.get(user)
        if card is None:
            return False
        if error or frame is None:
            short = (error or "unknown error").strip().splitlines()[0][:80]
            if card.picture.get_texture() is None:
                card.stack.set_visible_child_name("idle")
                card.hint.set_label(f"Preview unavailable\n{short}")
                card.hint.set_wrap(True)
            card.menu_button.set_tooltip_text(f"Preview: {error}\nClick for session actions")
            return False
        texture = Gdk.MemoryTexture.new(frame.width, frame.height, Gdk.MemoryFormat.R8G8B8X8,
                                        GLib.Bytes.new(frame.data), frame.width * 4)
        card.picture.set_texture(texture)
        card.stack.set_visible_child_name("live")
        card.menu_button.set_tooltip_text("Session quick actions")
        return False

    def toggle_preview(self, user):
        if user in self._preview_off:
            self._preview_off.discard(user)
        else:
            self._preview_off.add(user)
        self.refresh_previews()
        card = self._cards.get(user)
        if card:
            card.popover.popdown()

    def on_restart_all(self, *_):
        for session in list(self._sessions.values()):
            if session["running"] and session["username"] not in self.busy:
                self.on_restart(session)

    def on_windows_all(self, show):
        for session in list(self._sessions.values()):
            user = session["username"]
            if session["running"] and user not in self.busy and self._is_viewer_open(user) != show:
                self.on_toggle_viewer(session)

    def apply_preview_settings(self):
        interval = settings.load()["preview_interval"]
        if interval != self._preview_interval:
            self._preview_interval = interval
            if self._preview_source:
                GLib.source_remove(self._preview_source)
            self._preview_source = GLib.timeout_add_seconds(interval, self.refresh_previews)
        self.refresh_previews()

    def on_toggle_previews(self, *_):
        self._previews_hidden = not self._previews_hidden
        self.preview_btn.set_label("Show previews" if self._previews_hidden else "Hide previews")
        self.refresh_previews()

    def _is_viewer_open(self, user):
        viewer = self._viewers.get(user)
        return viewer is not None and viewer.poll() is None

    def _close_viewer(self, user):
        viewer = self._viewers.pop(user, None)
        if viewer and viewer.poll() is None:
            viewer.terminate()

    def on_toggle_viewer(self, session):
        user = session["username"]
        if self._is_viewer_open(user):
            self._hiding_viewers.add(user)
            self._close_viewer(user)
            self.refresh(force=True)
        else:
            self._hiding_viewers.discard(user)
            try:
                self._open_and_watch(session)
            except Exception as exc:
                alert(self, "Could not open the window", str(exc))
            self.refresh(force=True)

    def open_session_settings(self, session):
        self.dialog = SessionSettings(self, session)
        self.dialog.present()

    def run_op(self, user, fn, error_heading, ok_text=None, expect_stopped=False):
        self.busy.add(user)
        if expect_stopped:
            self._prev[user] = False
            self._recovery.suppress(user)
        self.refresh(force=True)

        def done(_result, err):
            self.busy.discard(user)
            if err:
                alert(self, error_heading, str(err))
            elif ok_text:
                self.toast_msg(ok_text)
            if not err:
                run_async(webhook.ensure_monitor, lambda *_: None)
            self.refresh(force=True)
        run_async(fn, done)

    def auto_restart_session(self, session):
        user = session["username"]
        self.busy.add(user)
        self.toast_msg(f"“{session['name']}” ended unexpectedly. Restarting…")

        def done(_result, err):
            self.busy.discard(user)
            if err:
                text = f"Auto-restart failed for “{session['name']}”. Start it manually to retry."
            else:
                text = f"Auto-restarted “{session['name']}” after an unexpected session exit."
            self.toast_msg(text)
            webhook.notify_recovery(user, text, failed=bool(err))
            if not err:
                run_async(webhook.ensure_monitor, lambda *_: None)
            self.refresh(force=True)
        run_async(lambda: client.start(user, auto_restarted=True), done)

    def _open_and_watch(self, session):
        user = session["username"]
        viewer = client.open_viewer(user, capture_errors=True)
        self._viewers[user] = viewer
        threading.Thread(target=self.watch_viewer, args=(viewer, session["name"], user), daemon=True).start()

    def on_launch(self, session, running):
        user = session["username"]
        if not running:
            self._recovery.arm(user)

        def work():
            if not running:
                client.start(user)
            self._open_and_watch(session)
        self.run_op(user, work, "Could not launch the session")

    def on_restart(self, session):
        user = session["username"]
        self._hiding_viewers.add(user)
        self._close_viewer(user)

        def work():
            client.stop(user)
            client.start(user)
            self._recovery.arm(user)
            self._hiding_viewers.discard(user)
            self._open_and_watch(session)
        self.run_op(user, work, "Could not restart the session", f"Restarted “{session['name']}”",
                    expect_stopped=True)

    def watch_viewer(self, viewer, name, user):
        _out, error = viewer.communicate()
        if self._viewers.get(user) is viewer:
            self._viewers.pop(user, None)
        intentional = user in self._hiding_viewers
        self._hiding_viewers.discard(user)
        if settings.logging_enabled():
            try:
                details = (error or "(no viewer stderr output)").strip()
                client.save_viewer_log(user, f"vncviewer exit code: {viewer.returncode}\n{details}")
            except Exception:
                pass
        refused = "Too many security failures" in (error or "")
        if (viewer.returncode or refused) and not intentional:
            detail = (error or "").strip().splitlines()
            message = detail[-1][:180] if detail else f"Viewer exited with code {viewer.returncode}"
            if refused:
                message = "the session refused the connection (blacklisted). Restart the session to fix it"
            webhook.notify_error(f"Viewer for {name} failed: {message}", user)
            GLib.idle_add(self.toast_msg, GLib.markup_escape_text(f"{name}: {message}"))
        GLib.idle_add(self.refresh)

    def on_stop(self, session):
        user = session["username"]
        self._hiding_viewers.add(user)
        self._close_viewer(user)
        self.run_op(user, lambda: client.stop(user), "Could not stop the session",
                    f"Stopped “{session['name']}”", expect_stopped=True)

    def on_start_all(self, *_):
        def done(sessions, err):
            if err or sessions is None:
                return
            stopped = [s for s in sessions if not s["running"] and s["username"] not in self.busy]
            if not sessions:
                self.toast_msg("No sessions to start")
            elif not stopped:
                self.toast_msg("All sessions are already running")
            else:
                for session in stopped:
                    self.on_launch(session, False)
        run_async(client.sessions, done)

    def on_stop_all(self, *_):
        def done(sessions, err):
            if err or sessions is None:
                return
            running = [s for s in sessions if s["running"] and s["username"] not in self.busy]
            if not running:
                self.toast_msg("No running sessions to stop")
            else:
                for session in running:
                    self.on_stop(session)
        run_async(client.sessions, done)


class PreviewImage(Gtk.Widget):
    """Paints a GdkTexture scaled to fit, without a ScrolledWindow bar."""

    def __init__(self):
        super().__init__()
        self.texture = None
        self.set_size_request(282, 158)
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_overflow(Gtk.Overflow.HIDDEN)

    def set_texture(self, texture):
        self.texture = texture
        self.queue_draw()

    def get_texture(self):
        return self.texture

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            return 0, 282, -1, -1
        return 0, 158, -1, -1

    def do_snapshot(self, snapshot):
        width, height = self.get_width(), self.get_height()
        texture = self.texture
        if texture is None:
            return
        tw, th = texture.get_width(), texture.get_height()
        if not tw or not th:
            return
        # Cover the box: a uniform thumbnail with no letterbox bars.
        scale = max(width / tw, height / th)
        draw_w, draw_h = tw * scale, th * scale
        snapshot.save()
        snapshot.translate(Graphene.Point().init((width - draw_w) / 2, (height - draw_h) / 2))
        snapshot.scale(scale, scale)
        snapshot.append_texture(texture, Graphene.Rect().init(0, 0, tw, th))
        snapshot.restore()


class SessionCard(Gtk.Box):
    def __init__(self, win, session):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.win, self.session = win, session
        self.user = session["username"]
        self._drag_x = self._drag_y = 0
        self._drag_active = False
        self._anim = None
        self.add_css_class("session-card")
        self.set_size_request(300, -1)
        self.set_hexpand(False)
        self.set_halign(Gtk.Align.START)
        self.set_valign(Gtk.Align.START)

        heading = Gtk.Box(spacing=10)
        name = Gtk.Label(label=session["name"], xalign=0, hexpand=True,
                         ellipsize=Pango.EllipsizeMode.END, max_width_chars=26)
        name.set_tooltip_text(f"{session['name']}, account {session['username']}")
        name.add_css_class("card-title")
        self.status = Gtk.Label()
        self.status.add_css_class("card-status")
        heading.append(name)
        heading.append(self.status)
        self.append(heading)
        try:
            gpu_text = client.card_gpu_label(session["username"])
        except Exception:
            gpu_text = "Auto"
        desktop_name = {"mate": "MATE", "xfce": "Xfce", "cinnamon": "Cinnamon", "lxqt": "LXQt"}.get(
            session.get("desktop", "mate"), session.get("desktop", "mate"))
        self.meta = Gtk.Label(label=f"{desktop_name} · {gpu_text}",
                              xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=30)
        self.meta.add_css_class("stat-key")
        self.meta.set_tooltip_text("Desktop and the GPU this session uses")
        self.append(self.meta)

        self.stack = Gtk.Stack(valign=Gtk.Align.FILL, halign=Gtk.Align.FILL)
        self.picture = PreviewImage()
        idle = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, halign=Gtk.Align.CENTER)
        idle.add_css_class("preview-idle")
        idle.append(Gtk.Box(vexpand=True))
        idle.append(Gtk.Image(icon_name="video-display-symbolic", pixel_size=30))
        self.hint = Gtk.Label(label="Waiting for preview")
        idle.append(self.hint)
        idle.append(Gtk.Box(vexpand=True))
        self.stack.add_named(self.picture, "live")
        self.stack.add_named(idle, "idle")
        self.stack.set_visible_child_name("idle")
        self.menu_button = Gtk.MenuButton(child=self.stack, always_show_arrow=False,
                                          tooltip_text="Session quick actions")
        self.menu_button.add_css_class("session-preview")
        self.menu_button.update_property([Gtk.AccessibleProperty.LABEL],
                                         [f"Quick actions for {session['name']}"])
        self.popover = Gtk.Popover()
        self.popover.add_css_class("quick-popover")
        self.popover.set_has_arrow(False)
        self.popover.set_size_request(260, -1)
        self.menu_button.set_popover(self.popover)
        self.menu_button.connect("notify::active", self.on_menu_active)
        self.append(self.menu_button)
        # One line, fixed width and height: a long Revo line must not resize the window.
        self.revo = Gtk.Label(label=" ", xalign=0, ellipsize=Pango.EllipsizeMode.END,
                              max_width_chars=30)
        self.revo.add_css_class("stat-key")
        self.revo.set_tooltip_text("What Revo is doing in this session right now")
        self.append(self.revo)
        # The whole card opens the same menu; action buttons keep their own clicks.
        card_click = Gtk.GestureClick(button=1)
        card_click.connect("released", self.on_card_click)
        self.add_controller(card_click)
        context_click = Gtk.GestureClick(button=3)
        context_click.connect("released", lambda *_args: self.open_menu())
        self.add_controller(context_click)
        self.set_tooltip_text("Click for session actions. Drag to reorder.")
        drag_source = Gtk.DragSource.new()
        drag_source.set_actions(Gdk.DragAction.MOVE)
        drag_source.connect("prepare", self.on_drag_prepare)
        drag_source.connect("drag-begin", self.on_drag_begin)
        drag_source.connect("drag-end", self.on_drag_end)
        self.add_controller(drag_source)
        drop_target = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)
        drop_target.connect("enter", self.on_drop_enter)
        drop_target.connect("leave", self.on_drop_leave)
        drop_target.connect("drop", self.on_drop)
        self.add_controller(drop_target)

        stats = Gtk.Grid(column_spacing=14, row_spacing=8, margin_top=6, margin_end=6, hexpand=True)
        self.stats = {}
        self.extra_stats = []
        for row, key in enumerate(("Memory", "CPU", "FPS", "Playtime", "Desktop")):
            caption = Gtk.Label(label=key, xalign=0)
            caption.set_size_request(56, -1)
            caption.add_css_class("stat-key")
            value = Gtk.Label(label="-", xalign=0, hexpand=True)
            value.set_size_request(100, -1)
            value.add_css_class("stat-value")
            stats.attach(caption, 0, row, 1, 1)
            stats.attach(value, 1, row, 1, 1)
            self.stats[key] = value
        for row, key in enumerate(("GPU", "VRAM"), start=5):
            caption = Gtk.Label(label=key, xalign=0)
            caption.set_size_request(56, -1)
            caption.add_css_class("stat-key")
            value = Gtk.Label(label="-", xalign=0, hexpand=True)
            value.set_size_request(100, -1)
            value.add_css_class("stat-value")
            caption.set_visible(False)
            value.set_visible(False)
            stats.attach(caption, 0, row, 1, 1)
            stats.attach(value, 1, row, 1, 1)
            self.stats[key] = value
            self.extra_stats.extend((caption, value))
        self.stats["Desktop"].set_label(session["desktop"].upper())
        self.append(stats)
        self.more = Gtk.Button(label="Show more", halign=Gtk.Align.START)
        self.more.add_css_class("flat")
        self.more.connect("clicked", self.on_more)
        self.append(self.more)

        actions = Gtk.Box(spacing=6)
        self.power = Gtk.Button(sensitive=False)
        self.power.add_css_class("suggested-action")
        self.power_content = Adw.ButtonContent()
        self.power.set_child(self.power_content)
        self.power.connect("clicked", self.on_power)
        self.desktop = Gtk.Button(hexpand=True)
        self.desktop_content = Adw.ButtonContent(icon_name="video-display-symbolic", label="Show")
        self.desktop.set_child(self.desktop_content)
        self.desktop.connect("clicked", lambda *_: self.win.on_toggle_viewer(self.win._sessions.get(self.user, self.session)))
        self.check = Gtk.Button(label="Check", tooltip_text="Check this session for known problems and fixes")
        self.check_content = Adw.ButtonContent(icon_name="dialog-warning-symbolic", label="Check")
        self.check.set_child(self.check_content)
        self.check.connect("clicked", lambda *_: show_check_dialog(self.win, self.win._sessions.get(self.user, self.session)))
        gear = Gtk.Button(icon_name="emblem-system-symbolic", tooltip_text="Session settings")
        gear.connect("clicked", lambda *_: self.win.open_session_settings(self.win._sessions.get(self.user, self.session)))
        actions.append(self.power)
        actions.append(self.desktop)
        actions.append(self.check)
        actions.append(gear)
        self.append(actions)
        self.refresh()

    def refresh(self):
        session = self.win._sessions.get(self.user, self.session)
        running = bool(session.get("running"))
        busy = self.user in self.win.busy
        self.status.set_label("Working…" if busy else "Running" if running else "Stopped")
        for cls in ("status-running", "status-stopped", "status-busy"):
            self.status.remove_css_class(cls)
        self.status.add_css_class("status-busy" if busy else "status-running" if running else "status-stopped")
        self.power_content.set_icon_name("media-playback-stop-symbolic" if running
                                         else "media-playback-start-symbolic")
        self.power_content.set_label("Stop" if running else "Start")
        self.power.set_sensitive(not busy)
        self.desktop_content.set_label("Hide" if self.win._is_viewer_open(self.user) else "Show")
        self.desktop.set_sensitive(running and not busy)

    def set_revo(self, text):
        self.revo.set_label(text or " ")
        self.revo.set_tooltip_text(text or "What Revo is doing in this session right now")

    def set_stats(self, stats, elapsed, fps=None):
        stats = stats or {}
        memory = stats.get("memory_bytes") or 0
        self.stats["Memory"].set_label(client.format_memory(memory) if memory else "-")
        cpu = stats.get("cpu_percent")
        self.stats["CPU"].set_label("-" if cpu is None else f"{cpu:.0f}%")
        running = bool(self.win._sessions.get(self.user, self.session).get("running"))
        self.stats["FPS"].set_label("-" if fps is None and not running else "sampling" if fps is None else str(int(fps)))
        self.stats["Playtime"].set_label("-" if elapsed is None else client.format_runtime(elapsed))
        gpu = stats.get("gpu_percent")
        self.stats["GPU"].set_label("-" if gpu is None else f"{gpu:.0f}%")
        vram = stats.get("vram_bytes") or 0
        self.stats["VRAM"].set_label(client.format_memory(vram) if vram else "-")

    def on_more(self, *_):
        show = not self.extra_stats[0].get_visible()
        for widget in self.extra_stats:
            widget.set_visible(show)
        self.more.set_label("Show less" if show else "Show more")

    def _spring_opacity(self, start, end):
        try:
            params = Adw.SpringParams.new(0.85, 1.0, 180.0)
            self._anim = Adw.SpringAnimation.new(
                self, start, end, params, Adw.PropertyAnimationTarget.new(self, "opacity"))
            self._anim.play()
        except Exception:
            self.set_opacity(end)

    def animate_in(self):
        self.set_opacity(0.72)
        self._spring_opacity(0.72, 1.0)

    def on_drag_prepare(self, _source, x, y):
        self._drag_x, self._drag_y = int(x), int(y)
        self.win._dragging_user = self.user
        return Gdk.ContentProvider.new_for_bytes(
            "text/plain;charset=utf-8", GLib.Bytes.new(self.user.encode("utf-8")))

    def on_drag_begin(self, source, _drag):
        self._drag_active = True
        try:
            paintable = Gtk.WidgetPaintable.new(self)
            source.set_icon(paintable, max(0, self._drag_x), max(0, self._drag_y))
        except Exception:
            pass
        self.set_opacity(0.35)

    def on_drag_end(self, _source, _drag, _delete):
        self._drag_active = False
        self.win._dragging_user = None
        self.remove_css_class("drop-target")
        self._spring_opacity(0.35, 1.0)

    def on_drop_enter(self, _target, _x, _y):
        if getattr(self.win, "_dragging_user", None) != self.user:
            self.add_css_class("drop-target")
        return Gdk.DragAction.MOVE

    def on_drop_leave(self, _target):
        self.remove_css_class("drop-target")

    def on_drop(self, _target, value, _x, _y):
        self.remove_css_class("drop-target")
        if isinstance(value, str):
            self.win.reorder_session(value, self.user)
            return True
        return False

    def on_power(self, *_):
        session = self.win._sessions.get(self.user, self.session)
        if session.get("running"):
            self.win.on_stop(session)
        else:
            self.win.on_launch(session, False)

    def on_menu_active(self, button, _pspec):
        if button.get_active():
            self.build_quick_menu(self.popover)

    def open_menu(self, *_):
        self.build_quick_menu(self.popover)
        self.menu_button.popup()

    def on_card_click(self, gesture, _n_press, x, y):
        target = self.pick(x, y, Gtk.PickFlags.DEFAULT)
        node = target
        while node is not None and node is not self:
            if isinstance(node, Gtk.Button):
                return  # preview button and action buttons handle themselves
            node = node.get_parent()
        self.open_menu()

    def build_quick_menu(self, pop):
        session = self.win._sessions.get(self.user, self.session)
        running = bool(session.get("running"))
        busy = self.user in self.win.busy
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.add_css_class("quick-list")
        pop.set_child(box)
        actions = [
            ("view-reveal-symbolic", "Enable preview" if self.user in self.win._preview_off else "Disable preview",
             lambda: self.win.toggle_preview(self.user), True),
            ("video-display-symbolic", "Hide window" if self.win._is_viewer_open(self.user) else "Show window",
             lambda: self.win.on_toggle_viewer(self.win._sessions.get(self.user, self.session)),
             running and not busy),
            ("media-playback-start-symbolic", "Start session",
             lambda: self.win.on_launch(self.win._sessions.get(self.user, self.session), False),
             not running and not busy),
            ("media-playback-stop-symbolic", "Stop session",
             lambda: self.win.on_stop(self.win._sessions.get(self.user, self.session)),
             running and not busy),
            ("view-refresh-symbolic", "Restart session",
             lambda: self.win.on_restart(self.win._sessions.get(self.user, self.session)),
             running and not busy),
            ("view-refresh-symbolic", "Refresh preview",
             lambda: (self.win.refresh_previews(), self.win.toast_msg("Refreshing preview…")), True),
            ("emblem-system-symbolic", "More…",
             lambda: self.win.open_session_settings(self.win._sessions.get(self.user, self.session)),
             not busy),
        ]
        for icon, label, callback, enabled in actions:
            row = Gtk.Button(has_frame=False)
            row.set_hexpand(True)
            row.set_halign(Gtk.Align.FILL)
            row.add_css_class("quick-row")
            content = Gtk.Box(spacing=10)
            image = Gtk.Image(icon_name=icon)
            image.set_pixel_size(16)
            content.append(image)
            content.append(Gtk.Label(label=label, xalign=0, hexpand=True))
            row.set_child(content)
            row.set_sensitive(enabled)
            row.connect("clicked", lambda _b, cb=callback, p=pop: (p.popdown(), cb()))
            box.append(row)


class App(Adw.Application):
    def __init__(self):
        demo = os.environ.get("RERDP_DEMO") == "1"
        super().__init__(application_id="org.rerdp.ReRdpDemo" if demo else APP_ID)
        self.win = None
        self._had_sessions = False
        self._discord_notice_shown = False
        self._changelog_presented = False
        self._update_checked = False
        self.tray = None

    def ensure_tray(self):
        if self.tray is None:
            self.tray = tray.TrayIcon(self.tray_show, self.tray_quit, self.tray_stop_all)
        if not self.tray.registered:
            try:
                self.tray._register_with_watcher()
            except Exception:
                pass
        return bool(self.tray.registered)

    def tray_show(self, *_):
        if self.win:
            self.win.set_visible(True)
            self.win.present()

    def tray_quit(self, *_):
        if self.win:
            self.win._allow_quit = True
        self.quit()

    def tray_stop_all(self, *_):
        if self.win:
            self.win.on_stop_all()

    def do_startup(self):
        Adw.Application.do_startup(self)
        for name, callback in (("settings", self.on_settings),
                               ("shortcuts", self.on_shortcuts),
                               ("quit", self.tray_quit),
                               ("new-session", lambda *_: self.win and self.win.on_create()),
                               ("refresh", lambda *_: self.win and self.win.refresh(force=True))):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)
        self.set_accels_for_action("app.new-session", ["<Primary>n"])
        self.set_accels_for_action("app.settings", ["<Primary>comma"])
        self.set_accels_for_action("app.refresh", ["<Primary>r", "F5"])

    def ask_tigervnc(self):
        d = Adw.AlertDialog.new(
            "Which TigerVNC build?",
            "Patched fixes the game camera and falls back automatically if a system update breaks it. "
            "Official uses the system TigerVNC: the camera stops at the window edge, but nothing bundled is run.")
        d.add_response("patched", "Patched (recommended)")
        d.add_response("official", "Official")
        d.set_response_appearance("patched", Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("patched")
        d.connect("response", self.on_tigervnc_answer)
        d.present(self.win)

    def on_tigervnc_answer(self, _dialog, choice):
        try:
            client.set_tigervnc_choice(choice)
        except client.HelperFailed as e:
            self.win.toast_msg(f"Could not save the choice: {e}")
            return
        camera._cache = None
        self.win.toast_msg("Saved. Applies from the next session start.")

    def _show_eula(self):
        text = (
            "ReRDP licence\n\n"
            "ReRDP is free software under the PolyForm Noncommercial License 1.0.0 "
            "(https://polyformproject.org/licenses/noncommercial/1.0.0/). It comes with no warranty, "
            "to the extent the law allows. The full text is in the LICENSE file and under Settings, License.\n\n"
            "Risk notice\n\n"
            "Roblox's Terms of Use may prohibit multiple instances, third-party clients, automation or "
            "modifications. Roblox may restrict or permanently ban accounts that use them.\n\n"
            "ReRDP is not affiliated with or endorsed by Roblox Corporation.\n\n"
            "Diagnostics\n\n"
            "ReRDP saves session logs by default. On first launch after this screen it will ask whether "
            "ReRDP may automatically send scrubbed anonymous logs and error reports to the developer every "
            "10 minutes and on errors while you are using the app. It also sends an anonymous ID "
            "for this computer and a fixed anonymous log name (shown in Settings, Other) so the developer can count users "
            "and active use by hour. User names, home paths, IDs, UUIDs, emails and IP addresses are removed "
            "first. You can change this any time in Settings, Other. The Contact me form in Settings only "
            "sends what you write, the optional log name, optional logs and files you choose to attach.\n\n"
            "By clicking Accept you confirm that:\n\n"
            "1. You have read and accept the licence terms of ReRDP.\n\n"
            "2. You understand the risk that Roblox may ban your account for using multiple instances "
            "or a third-party client, and you use ReRDP at your own risk and on your own "
            "responsibility.\n\n"
            "Scroll to the end to enable Accept.")
        dialog = Adw.Dialog(title="Before you start", content_width=560, content_height=520)
        view = Adw.ToolbarView()
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        accept = Gtk.Button(label="Accept")
        accept.add_css_class("suggested-action")
        accept.set_sensitive(False)
        header.pack_end(accept)
        view.add_top_bar(header)
        label = Gtk.Label(label=text, wrap=True, xalign=0, margin_top=18, margin_bottom=18,
                          margin_start=18, margin_end=18)
        scrolled = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scrolled.set_child(label)
        view.set_content(scrolled)
        dialog.set_child(view)
        adjustment = scrolled.get_vadjustment()

        def check(*_):
            if adjustment.get_value() + adjustment.get_page_size() >= adjustment.get_upper() - 4:
                accept.set_sensitive(True)

        adjustment.connect("value-changed", check)
        scrolled.connect("map", lambda *_: GLib.idle_add(check))

        def accepted(*_):
            state = settings.load()
            state["eula_seen"] = True
            settings.save(state)
            dialog.close()
            self._continue_first_run()

        accept.connect("clicked", accepted)
        self._eula_dialog = dialog
        dialog.present(self.win)

    def _show_diagnostics_prompt(self):
        dialog = Adw.AlertDialog.new(
            "Send anonymous logs?",
            "ReRDP can automatically send scrubbed session logs and error reports to the developer "
            "every 10 minutes and when something fails while you are using the app. It also sends an "
            "anonymous ID for this computer and a fixed log name like FurnaceCowSeptember so users and active "
            "use by hour can be counted. User names, home paths, IDs, UUIDs, emails and IP addresses are "
            "removed first.\n\n"
            "You can change this any time in Settings, Other.")
        dialog.add_response("deny", "No thanks")
        dialog.add_response("allow", "Allow")
        dialog.set_response_appearance("allow", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("allow")

        def done(_d, response):
            state = settings.load()
            state["diagnostics_asked"] = True
            state["webhook"] = webhook.config({**state["webhook"],
                                               "logs_enabled": response == "allow"})
            settings.save(state)
            if state["webhook"].get("logs_enabled"):
                run_async(webhook.ensure_monitor, lambda *_: None)
            self._continue_first_run()

        dialog.connect("response", done)
        dialog.present(self.win)
        self._diagnostics_dialog = dialog

    def _show_discord_notice(self):
        """One-time notice about the new Discord server; stops by itself after the last day."""
        if (self._discord_notice_shown or datetime.date.today() > DISCORD_NOTICE_LAST_DAY
                or settings.load()["discord_notice_seen"]):
            return
        self._discord_notice_shown = True
        dialog = Adw.AlertDialog.new(
            "We have a new Discord server",
            f"Join the new ReRDP server for help, updates and bug reports:\n\n{DISCORD_URL}")
        dialog.add_response("later", "Close")
        dialog.add_response("open", "Join Discord")
        dialog.set_response_appearance("open", Adw.ResponseAppearance.SUGGESTED)

        def done(_d, response):
            settings.save(dict(settings.load(), discord_notice_seen=True))
            if response == "open":
                Gtk.show_uri(self.win, DISCORD_URL, 0)

        dialog.connect("response", done)
        dialog.present(self.win)

    def _continue_first_run(self):
        state = settings.load()
        show_welcome = state.get("show_welcome", True)
        if not state.get("diagnostics_asked", False):
            self._show_diagnostics_prompt()
            return
        self._show_discord_notice()              # first, so the other startup dialogs open above it
        if not camera.decided():
            self.ask_tigervnc()
        if not self._update_checked and os.environ.get("RERDP_DEMO") != "1":
            self._update_checked = True
            run_async(updates.latest,
                      lambda result, err: self.win.show_update_result(result, err, quiet=True))
        if not self._changelog_presented:
            notes = changelog.pending()
            if notes:
                self._changelog_presented = True
                dialog, header, page = form_dialog(f"What's new in ReRDP {__display_version__}")
                group = Adw.PreferencesGroup()
                label = Gtk.Label(label=notes, wrap=True, selectable=True, xalign=0)
                group.add(label)
                page.add(group)

                def dismissed(*_):
                    try:
                        changelog.acknowledge()
                    except OSError as error:
                        self.win.toast_msg(f"Could not save changelog acknowledgment: {error}")

                got_it = Gtk.Button(label="Got it")
                got_it.add_css_class("suggested-action")
                got_it.connect("clicked", lambda *_: (dismissed(), dialog.close()))
                header.pack_end(got_it)
                dialog.connect("closed", dismissed)
                self._changelog_dialog = dialog
                dialog.present(self.win)
        if show_welcome and not self._changelog_presented and not settings.load().get("guide_seen", False):
            state = settings.load()
            state["guide_seen"] = True
            settings.save(state)
            show_guide(self.win)

    def do_activate(self):
        if self.win is None:
            state = settings.load()
            if state.get("theme_version", 0) < 1:
                # One-time move from the old loud default to the calm Slate surface.
                state["theme"] = "mono"
                state["theme_version"] = 1
                settings.save(state)
            self.css = Gtk.CssProvider()
            self.apply_theme(state.get("theme", "slate"))
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            self.win = MainWindow(self)
            if settings.load().get("close_to_tray", False):
                self.ensure_tray()
            if settings.load().get("diagnostics_asked", False):
                run_async(webhook.ensure_monitor, lambda *_: None)
        self.win.present()
        if not getattr(self, "_eula_shown", False) and not settings.load().get("eula_seen", False):
            self._eula_shown = True
            self._show_eula()
            return
        self._continue_first_run()

    def on_settings(self, *_):
        self.win.dialog = SettingsDialog(self.win)
        self.win.dialog.present()

    def on_shortcuts(self, *_):
        d = Adw.AlertDialog.new(
            "Keyboard shortcuts",
            "Ctrl+N    New session\n"
            "Ctrl+R    Refresh now (F5 also works)\n"
            "Ctrl+,    Open Settings\n"
            "Right-click a card    Session actions")
        d.add_response("ok", "OK")
        d.present(self.win)

    def do_shutdown(self):
        if self._had_sessions:
            portals.schedule_recovery()
        Adw.Application.do_shutdown(self)

    def apply_theme(self, key):
        colors = theme_colors(key)
        Adw.StyleManager.get_default().set_color_scheme(
            Adw.ColorScheme.FORCE_LIGHT if key == "white" else Adw.ColorScheme.FORCE_DARK)
        self.css.load_from_data(theme_css(key))
        return colors


def run():
    return App().run(None)
