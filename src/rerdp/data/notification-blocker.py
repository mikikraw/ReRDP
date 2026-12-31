#!/usr/bin/env python3
"""Own org.freedesktop.Notifications in the session and silently swallow notifications."""
import os

import gi
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gio, GLib

XML = """
<node>
  <interface name="org.freedesktop.Notifications">
    <method name="Notify">
      <arg type="s" direction="in"/>
      <arg type="u" direction="in"/>
      <arg type="s" direction="in"/>
      <arg type="s" direction="in"/>
      <arg type="s" direction="in"/>
      <arg type="as" direction="in"/>
      <arg type="a{sv}" direction="in"/>
      <arg type="i" direction="in"/>
      <arg type="u" direction="out"/>
    </method>
    <method name="CloseNotification"><arg type="u" direction="in"/></method>
    <method name="GetCapabilities"><arg type="as" direction="out"/></method>
    <method name="GetServerInformation">
      <arg type="s" direction="out"/>
      <arg type="s" direction="out"/>
      <arg type="s" direction="out"/>
      <arg type="s" direction="out"/>
    </method>
    <signal name="NotificationClosed"><arg type="u"/><arg type="u"/></signal>
    <signal name="ActionInvoked"><arg type="u"/><arg type="s"/></signal>
  </interface>
</node>
"""


def main():
    loop = GLib.MainLoop()
    sequence = [0]
    node = Gio.DBusNodeInfo.new_for_xml(XML)

    def call(conn, sender, path, interface, method, params, invocation):
        if method == "Notify":
            sequence[0] += 1
            invocation.return_value(GLib.Variant("(u)", (sequence[0],)))
        elif method == "GetCapabilities":
            invocation.return_value(GLib.Variant("(as)", ([],)))
        elif method == "GetServerInformation":
            invocation.return_value(GLib.Variant("(ssss)", ("ReRDP", "ReRDP", "1.0", "1.2")))
        elif method == "CloseNotification":
            invocation.return_value(None)
        else:
            invocation.return_value(None)

    conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    conn.register_object("/org/freedesktop/Notifications", node.interfaces[0], call, None, None)

    def acquired(*_args):
        ready = os.environ.get("RERDP_NOTIFY_READY")
        if ready:
            try:
                open(ready, "w").close()
            except OSError:
                pass

    def lost(*_args):
        pass

    Gio.bus_own_name_on_connection(
        conn, "org.freedesktop.Notifications", Gio.BusNameOwnerFlags.REPLACE, acquired, lost)
    try:
        loop.run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
