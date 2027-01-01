"""Minimal StatusNotifierItem tray icon over D-Bus, with a small DBusMenu."""
import os

import gi
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gio, GLib

WATCHER = "org.kde.StatusNotifierWatcher"
ITEM_PATH = "/StatusNotifierItem"
MENU_PATH = "/MenuBar"

SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="OverlayIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionMovieName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
    <method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
    <method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
    <method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewAttentionIcon"/>
    <signal name="NewOverlayIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus"><arg type="s"/></signal>
  </interface>
</node>
"""

MENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg type="i" direction="in"/>
      <arg type="i" direction="in"/>
      <arg type="as" direction="in"/>
      <arg type="u" direction="out"/>
      <arg type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg type="ai" direction="in"/>
      <arg type="as" direction="in"/>
      <arg type="a(ia{sv})" direction="out"/>
    </method>
    <method name="Event">
      <arg type="i" direction="in"/>
      <arg type="s" direction="in"/>
      <arg type="v" direction="in"/>
      <arg type="u" direction="in"/>
    </method>
    <method name="AboutToShow">
      <arg type="i" direction="in"/>
      <arg type="b" direction="out"/>
    </method>
    <signal name="LayoutUpdated">
      <arg type="u"/><arg type="i"/>
    </signal>
    <signal name="ItemsPropertiesUpdated">
      <arg type="a(ia{sv})"/><arg type="a(ia{sv})"/>
    </signal>
  </interface>
</node>
"""


class TrayIcon:
    """Own a StatusNotifierItem and DBusMenu on the session bus."""

    def __init__(self, on_show, on_quit, on_stop_all=None):
        self.on_show = on_show
        self.on_quit = on_quit
        self.on_stop_all = on_stop_all or (lambda: None)
        self.title = "ReRDP"
        self.registered = False
        self._revision = 1
        self._conn = None
        self._bus_name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        self._own_id = 0
        self._watch_id = 0
        self._start()

    def _start(self):
        try:
            self._conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error:
            return
        self._sni = Gio.DBusNodeInfo.new_for_xml(SNI_XML).interfaces[0]
        self._menu = Gio.DBusNodeInfo.new_for_xml(MENU_XML).interfaces[0]
        try:
            self._conn.register_object(ITEM_PATH, self._sni, self._sni_call, self._sni_get, None)
            self._conn.register_object(MENU_PATH, self._menu, self._menu_call, self._menu_get, None)
        except GLib.Error:
            return
        self._watch_id = Gio.bus_watch_name(
            Gio.BusType.SESSION, WATCHER, Gio.BusNameWatcherFlags.NONE,
            self._watcher_appeared, self._watcher_vanished)
        self._own_id = Gio.bus_own_name_on_connection(
            self._conn, self._bus_name, Gio.BusNameOwnerFlags.NONE,
            self._name_acquired, self._name_lost)

    def _name_acquired(self, *_):
        self._register_with_watcher()

    def _name_lost(self, *_):
        self.registered = False

    def _watcher_appeared(self, *_):
        self._register_with_watcher()

    def _watcher_vanished(self, *_):
        self.registered = False

    def _register_with_watcher(self):
        if not self._conn:
            return
        try:
            result = self._conn.call_sync(
                WATCHER, "/StatusNotifierWatcher", WATCHER, "RegisterStatusNotifierItem",
                GLib.Variant("(s)", (self._bus_name,)), None,
                Gio.DBusCallFlags.NONE, 2000, None)
            self.registered = result is not None
        except GLib.Error:
            self.registered = False

    def update_title(self, title):
        if title and title != self.title:
            self.title = title
            if self._conn:
                try:
                    self._conn.emit_signal(None, ITEM_PATH, "org.kde.StatusNotifierItem", "NewTitle", None)
                except GLib.Error:
                    pass

    def _sni_get(self, _conn, _sender, _path, _iface, prop):
        values = {
            "Category": GLib.Variant("s", "ApplicationStatus"),
            "Id": GLib.Variant("s", "rerdp"),
            "Title": GLib.Variant("s", self.title),
            "Status": GLib.Variant("s", "Active"),
            "WindowId": GLib.Variant("i", 0),
            "IconName": GLib.Variant("s", "org.rerdp.ReRdp"),
            "IconPixmap": GLib.Variant("a(iiay)", []),
            "OverlayIconName": GLib.Variant("s", ""),
            "OverlayIconPixmap": GLib.Variant("a(iiay)", []),
            "AttentionIconName": GLib.Variant("s", ""),
            "AttentionIconPixmap": GLib.Variant("a(iiay)", []),
            "AttentionMovieName": GLib.Variant("s", ""),
            "ToolTip": GLib.Variant("(sa(iiay)ss)", ("", [], self.title, "Show ReRDP")),
            "ItemIsMenu": GLib.Variant("b", False),
            "Menu": GLib.Variant("o", MENU_PATH),
        }
        return values.get(prop)

    def _sni_call(self, _conn, _sender, _path, _iface, method, _params, invocation):
        if method == "Activate":
            self.on_show()
        elif method == "SecondaryActivate":
            self.on_show()
        elif method == "ContextMenu":
            self._sni_call(_conn, _sender, _path, _iface, "Activate", None, invocation)
            return
        invocation.return_value(None)

    def _menu_get(self, _conn, _sender, _path, _iface, prop):
        values = {
            "Version": GLib.Variant("u", 3),
            "TextDirection": GLib.Variant("s", "ltr"),
            "Status": GLib.Variant("s", "normal"),
            "IconThemePath": GLib.Variant("as", []),
        }
        return values.get(prop)

    def _menu_items(self):
        return {
            0: {"children-display": GLib.Variant("s", "submenu")},
            1: {"label": GLib.Variant("s", "Show ReRDP"), "enabled": GLib.Variant("b", True),
                "visible": GLib.Variant("b", True)},
            2: {"label": GLib.Variant("s", "Stop all sessions"), "enabled": GLib.Variant("b", True),
                "visible": GLib.Variant("b", True)},
            3: {"label": GLib.Variant("s", "Quit ReRDP"), "enabled": GLib.Variant("b", True),
                "visible": GLib.Variant("b", True)},
        }

    def _children(self, item_id):
        return [1, 2, 3] if item_id == 0 else []

    def _layout(self, item_id):
        items = self._menu_items()
        props = items.get(item_id, {})
        children = [self._layout(child) for child in self._children(item_id)]
        return GLib.Variant("(ia{sv}av)", (item_id, props, children))

    def _menu_call(self, _conn, _sender, _path, _iface, method, params, invocation):
        if method == "GetLayout":
            invocation.return_value(GLib.Variant("(u(ia{sv}av))", (self._revision, self._layout(0))))
        elif method == "GetGroupProperties":
            ids = params.unpack()[0]
            items = self._menu_items()
            wanted = ids or list(items)
            rows = [(i, items.get(i, {})) for i in wanted if i in items]
            invocation.return_value(GLib.Variant("(a(ia{sv}))", (rows,)))
        elif method == "AboutToShow":
            invocation.return_value(GLib.Variant("(b)", (True,)))
        elif method == "Event":
            item_id, event_id = params.unpack()[0], params.unpack()[1]
            if event_id == "clicked":
                if item_id == 1:
                    self.on_show()
                elif item_id == 2:
                    self.on_stop_all()
                elif item_id == 3:
                    self.on_quit()
            invocation.return_value(None)
        else:
            invocation.return_value(None)

    def close(self):
        if self._own_id:
            Gio.bus_unown_name(self._own_id)
            self._own_id = 0
        if self._watch_id:
            Gio.bus_unwatch_name(self._watch_id)
            self._watch_id = 0
        self.registered = False
