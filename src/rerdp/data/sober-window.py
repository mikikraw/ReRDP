#!/usr/bin/env python3
                                                                             
import ctypes as C
from ctypes.util import find_library
import select
import sys

PROPERTY_CHANGE_MASK = 1 << 22


TITLEBAR_WM_CLASSES = (b"sober", b"org.vinegarhq.sober", b"cordial")


def hides_titlebar(wm_class):
    """Match WM_CLASS components of apps whose titlebar ReRDP removes."""
    return any(part.lower() in TITLEBAR_WM_CLASSES or part.lower().endswith(b".cordial")
               for part in wm_class.split(b"\0"))


class X11:
    def __init__(self):
        self.lib = C.CDLL(find_library("X11") or "libX11.so.6")
        pointer, ulong, integer = C.c_void_p, C.c_ulong, C.c_int
        byte_pointer = C.POINTER(C.c_ubyte)
        signatures = {
            "XOpenDisplay": (pointer, [C.c_char_p]),
            "XCloseDisplay": (integer, [pointer]),
            "XDefaultRootWindow": (ulong, [pointer]),
            "XConnectionNumber": (integer, [pointer]),
            "XInternAtom": (ulong, [pointer, C.c_char_p, integer]),
            "XSelectInput": (integer, [pointer, ulong, C.c_long]),
            "XFlush": (integer, [pointer]),
            "XPending": (integer, [pointer]),
            "XNextEvent": (integer, [pointer, pointer]),
            "XFree": (integer, [pointer]),
            "XSetErrorHandler": (pointer, [pointer]),
            "XGetWindowProperty": (integer, [pointer, ulong, ulong, C.c_long, C.c_long, integer, ulong,
                                            C.POINTER(ulong), C.POINTER(integer), C.POINTER(ulong),
                                            C.POINTER(ulong), C.POINTER(byte_pointer)]),
            "XChangeProperty": (integer, [pointer, ulong, ulong, ulong, integer, integer, pointer, integer]),
        }
        for name, (result, args) in signatures.items():
            function = getattr(self.lib, name)
            function.restype, function.argtypes = result, args
                                                                            
        self.error_handler = C.CFUNCTYPE(integer, pointer, pointer)(lambda _display, _error: 0)
        self.lib.XSetErrorHandler(self.error_handler)
        self.display = self.lib.XOpenDisplay(None)
        if not self.display:
            raise RuntimeError("cannot open the session display")
        self.root = self.lib.XDefaultRootWindow(self.display)
        self.atoms = {name: self.lib.XInternAtom(self.display, name.encode(), False)
                      for name in ("_NET_CLIENT_LIST", "WM_CLASS", "_MOTIF_WM_HINTS", "WINDOW", "STRING")}
        self.watch(self.root)

    def property(self, window, name, kind, expected_format):
        actual_type, count, remaining = C.c_ulong(), C.c_ulong(), C.c_ulong()
        fmt = C.c_int()
        data = C.POINTER(C.c_ubyte)()
        status = self.lib.XGetWindowProperty(
            self.display, window, self.atoms[name], 0, 4096, False, self.atoms[kind],
            C.byref(actual_type), C.byref(fmt), C.byref(count), C.byref(remaining), C.byref(data))
        try:
            if status or actual_type.value != self.atoms[kind] or fmt.value != expected_format or not data:
                return b"" if expected_format == 8 else []
            if expected_format == 8:
                return C.string_at(data, count.value)
                                                                                     
            return list(C.cast(data, C.POINTER(C.c_ulong))[:count.value])
        finally:
            if data:
                self.lib.XFree(data)

    def clients(self):
        return self.property(self.root, "_NET_CLIENT_LIST", "WINDOW", 32)

    def window_class(self, window):
        return self.property(window, "WM_CLASS", "STRING", 8)

    def watch(self, window):
        self.lib.XSelectInput(self.display, window, PROPERTY_CHANGE_MASK)

    def undecorate(self, window):
        hints = (C.c_ulong * 5)(2, 0, 0, 0, 0)
        atom = self.atoms["_MOTIF_WM_HINTS"]
        self.lib.XChangeProperty(self.display, window, atom, atom, 32, 0, hints, 5)

    def close(self):
        self.lib.XCloseDisplay(self.display)


class Watcher:
    def __init__(self, x11):
        self.x11 = x11
        self.watched = set()
        self.applied = set()

    def refresh(self):
        windows = set(self.x11.clients())
        self.applied.intersection_update(windows)
        for window in windows:
            if window not in self.watched:
                self.x11.watch(window)
            if window not in self.applied and hides_titlebar(self.x11.window_class(window)):
                self.x11.undecorate(window)
                self.applied.add(window)
        self.watched = windows


def main():
    x11 = X11()
    try:
        watcher = Watcher(x11)
        watcher.refresh()
        event = (C.c_long * 24)()
        fd = x11.lib.XConnectionNumber(x11.display)
        while True:
            x11.lib.XFlush(x11.display)
            if not x11.lib.XPending(x11.display):
                select.select([fd], [], [])
            while x11.lib.XPending(x11.display):
                x11.lib.XNextEvent(x11.display, C.byref(event))
            watcher.refresh()
    finally:
        x11.close()


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError) as exc:
        print(f"ReRDP: titlebar policy unavailable: {exc}", file=sys.stderr)
        sys.exit(1)
