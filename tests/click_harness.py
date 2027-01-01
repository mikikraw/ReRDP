"""Disposable X11 display and click target for macro-click tests.

The suite cannot rely on GTK, tkinter, xev or xwininfo, so this harness uses
only Xvfb, xdotool and libX11 through ctypes.  A plain window exposes solid
coloured buttons; xdotool sends real XTest pointer events, and the window
reports the ButtonPress/ButtonRelease/MotionNotify events it received.
"""
import ctypes as C
from ctypes.util import find_library
import os
import select
import shutil
import subprocess
import time

from macro_targets import Pixels

BUTTON_PRESS = 4
BUTTON_RELEASE = 5
MOTION_NOTIFY = 6
BUTTON_PRESS_MASK = 1 << 2
BUTTON_RELEASE_MASK = 1 << 3
POINTER_MOTION_MASK = 1 << 6
EXPOSURE_MASK = 1 << 15

WHITE = (255, 255, 255)


def available():
    return all(shutil.which(tool) for tool in ("Xvfb", "xdotool", "xdpyinfo"))


def _pixel(color):
    return (color[0] << 16) | (color[1] << 8) | color[2]


class InputEvent:
    def __init__(self, kind, x, y, x_root, y_root, button=0):
        self.kind, self.x, self.y = kind, x, y
        self.x_root, self.y_root, self.button = x_root, y_root, button

    def __repr__(self):
        return f"InputEvent({self.kind!r}, {self.x}, {self.y}, button={self.button})"


class _XButtonEvent(C.Structure):
    _fields_ = [
        ("type", C.c_int), ("serial", C.c_ulong), ("send_event", C.c_int),
        ("display", C.c_void_p), ("window", C.c_ulong), ("root", C.c_ulong),
        ("subwindow", C.c_ulong), ("time", C.c_ulong),
        ("x", C.c_int), ("y", C.c_int), ("x_root", C.c_int), ("y_root", C.c_int),
        ("state", C.c_uint), ("button", C.c_uint), ("same_screen", C.c_int),
        ("pad", C.c_int),
    ]


class _XEvent(C.Union):
    _fields_ = [("type", C.c_int), ("button", _XButtonEvent), ("pad", C.c_long * 24)]


class TemporaryDisplay:
    """An Xvfb server that exists only for one test."""

    def __init__(self):
        self.name = None
        self.proc = None

    def __enter__(self):
        if not available():
            raise RuntimeError("Xvfb, xdotool or xdpyinfo is missing")
        last = None
        for number in range(90, 190):
            if (os.path.exists(f"/tmp/.X11-unix/X{number}")
                    or os.path.exists(f"/tmp/.X{number}-lock")):
                continue
            name = f":{number}"
            proc = subprocess.Popen(
                ["Xvfb", name, "-screen", "0", "1024x768x24", "-nolisten", "tcp", "-ac"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            last = proc
            if self._ready(name, proc):
                self.name, self.proc = name, proc
                return self
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        raise RuntimeError(f"could not start Xvfb: {last}")

    @staticmethod
    def _ready(name, proc):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return False
            result = subprocess.run(["xdpyinfo", "-display", name],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if result.returncode == 0:
                return True
            time.sleep(0.05)
        return False

    def target(self, x=100, y=100, width=400, height=300):
        return ClickTarget(self.name, x, y, width, height)

    def isolated_env(self, home):
        """Environment for GUI children: no live desktop, bus or user config."""
        if self.proc is None or self.proc.poll() is not None:
            raise RuntimeError("the disposable display is not running")
        runtime = os.path.join(home, "runtime")
        os.makedirs(runtime, mode=0o700, exist_ok=True)
        # No service directories: GUI tests must not start portals or FUSE mounts.
        with open(os.path.join(home, "bus.conf"), "w") as config:
            config.write('<busconfig><type>session</type><listen>unix:tmpdir=/tmp</listen>'
                         '<auth>EXTERNAL</auth><policy context="default">'
                         '<allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/>'
                         '<allow own="*"/></policy></busconfig>')
        return {
            "PATH": os.environ["PATH"], "HOME": home, "DISPLAY": self.name,
            "XDG_CONFIG_HOME": os.path.join(home, ".config"),
            "XDG_DATA_HOME": os.path.join(home, ".local/share"),
            "XDG_CACHE_HOME": os.path.join(home, ".cache"),
            "XDG_STATE_HOME": os.path.join(home, ".local/state"),
            "XDG_RUNTIME_DIR": runtime, "XDG_SESSION_TYPE": "x11",
            "XDG_CURRENT_DESKTOP": "XFCE", "GDK_BACKEND": "x11",
            "GSK_RENDERER": "cairo", "GTK_A11Y": "none",
            "GIO_USE_VFS": "local", "GSETTINGS_BACKEND": "memory",
            "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1",
        }

    def __exit__(self, *exc):
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)


class ClickTarget:
    """A window manager-less X11 window with coloured, clickable rectangles."""

    def __init__(self, display_name, x, y, width, height):
        self.env = dict(os.environ, DISPLAY=display_name)
        self.x, self.y = x, y
        self.width, self.height = width, height
        self.buttons = {}
        self.lib = C.CDLL(find_library("X11") or "libX11.so.6")
        self._signatures()
        self.display = self.lib.XOpenDisplay(display_name.encode())
        if not self.display:
            raise RuntimeError(f"cannot open {display_name}")
        root = self.lib.XDefaultRootWindow(self.display, self.lib.XDefaultScreen(self.display))
        self.root = root
        self.window = self.lib.XCreateSimpleWindow(
            self.display, root, x, y, width, height, 0, _pixel(WHITE), _pixel(WHITE))
        self.lib.XStoreName(self.display, self.window, b"ReRDP macro click target")
        self.lib.XSelectInput(self.display, self.window,
                              BUTTON_PRESS_MASK | BUTTON_RELEASE_MASK
                              | POINTER_MOTION_MASK | EXPOSURE_MASK)
        self.gc = self.lib.XCreateGC(self.display, self.window, 0, None)
        self.fd = self.lib.XConnectionNumber(self.display)
        self.lib.XMapWindow(self.display, self.window)
        self.lib.XSync(self.display, 0)

    def _signatures(self):
        pointer, window, drawable = C.c_void_p, C.c_ulong, C.c_ulong
        signatures = {
            "XOpenDisplay": (pointer, [C.c_char_p]),
            "XCloseDisplay": (C.c_int, [pointer]),
            "XDefaultScreen": (C.c_int, [pointer]),
            "XDefaultRootWindow": (window, [pointer]),
            "XCreateSimpleWindow": (window, [pointer, window, C.c_int, C.c_int, C.c_uint,
                                              C.c_uint, C.c_uint, C.c_ulong, C.c_ulong]),
            "XDestroyWindow": (C.c_int, [pointer, window]),
            "XSelectInput": (C.c_int, [pointer, window, C.c_long]),
            "XMapWindow": (C.c_int, [pointer, window]),
            "XStoreName": (C.c_int, [pointer, window, C.c_char_p]),
            "XCreateGC": (C.c_void_p, [pointer, drawable, C.c_ulong, C.c_void_p]),
            "XFreeGC": (C.c_int, [pointer, C.c_void_p]),
            "XSetForeground": (C.c_int, [pointer, C.c_void_p, C.c_ulong]),
            "XFillRectangle": (C.c_int, [pointer, drawable, C.c_void_p,
                                         C.c_int, C.c_int, C.c_uint, C.c_uint]),
            "XSync": (C.c_int, [pointer, C.c_int]),
            "XConnectionNumber": (C.c_int, [pointer]),
            "XPending": (C.c_int, [pointer]),
            "XNextEvent": (C.c_int, [pointer, C.c_void_p]),
            "XGetImage": (pointer, [pointer, drawable, C.c_int, C.c_int, C.c_uint,
                                    C.c_uint, C.c_ulong, C.c_int]),
            "XGetPixel": (C.c_ulong, [pointer, C.c_int, C.c_int]),
            "XDestroyImage": (C.c_int, [pointer]),
        }
        for name, (result, args) in signatures.items():
            function = getattr(self.lib, name)
            function.restype, function.argtypes = result, args

    def button(self, name, x, y, width, height, color):
        self.buttons[name] = (x, y, width, height, color)
        self._paint()
        return self

    def _paint(self):
        self.lib.XSetForeground(self.display, self.gc, _pixel(WHITE))
        self.lib.XFillRectangle(self.display, self.window, self.gc,
                                0, 0, self.width, self.height)
        for x, y, width, height, color in self.buttons.values():
            self.lib.XSetForeground(self.display, self.gc, _pixel(color))
            self.lib.XFillRectangle(self.display, self.window, self.gc,
                                    x, y, width, height)
        self.lib.XSync(self.display, 0)

    def pixels(self):
        """Read visible pixels from the 24-bit Xvfb root, including occluders."""
        self.lib.XSync(self.display, 0)
        snapshot = self.lib.XGetImage(self.display, self.root, self.x, self.y,
                                     self.width, self.height, C.c_ulong(-1).value, 2)
        if not snapshot:
            raise RuntimeError("cannot capture the test display")
        try:
            image = Pixels(width=self.width, height=self.height)
            for y in range(self.height):
                for x in range(self.width):
                    pixel = self.lib.XGetPixel(snapshot, x, y)
                    offset = y * image.stride + x * 3
                    image.data[offset:offset + 3] = bytes(
                        ((pixel >> 16) & 255, (pixel >> 8) & 255, pixel & 255))
            return image
        finally:
            self.lib.XDestroyImage(snapshot)

    def cover(self, x, y, width, height):
        """Paint an obstruction without updating the test's button model."""
        self.lib.XSetForeground(self.display, self.gc, _pixel(WHITE))
        self.lib.XFillRectangle(self.display, self.window, self.gc, x, y, width, height)
        self.lib.XSync(self.display, 0)

    def local_center(self, name):
        """The detector's centre: the middle of the pixel bounding box."""
        x, y, width, height, _ = self.buttons[name]
        return x + (width - 1) // 2, y + (height - 1) // 2

    def root_point(self, local):
        return self.x + local[0], self.y + local[1]

    def xdotool(self, *args):
        result = subprocess.run(["xdotool", *map(str, args)], env=self.env,
                                capture_output=True, text=True, timeout=20)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or f"xdotool {args} failed")
        return result.stdout

    def click(self, local, button=1, repeat=1):
        x, y = self.root_point(local)
        self.xdotool("mousemove", "--sync", x, y,
                     "click", "--repeat", repeat, "--delay", 80, button)

    def drag(self, start, end, button=1):
        x1, y1 = self.root_point(start)
        x2, y2 = self.root_point(end)
        middle = ((x1 + x2) // 2, (y1 + y2) // 2)
        self.xdotool("mousemove", "--sync", x1, y1,
                     "mousedown", button,
                     "mousemove", "--sync", *middle,
                     "mousemove", "--sync", x2, y2,
                     "mouseup", button)

    def pointer(self):
        fields = {}
        for line in self.xdotool("getmouselocation", "--shell").splitlines():
            key, _, value = line.partition("=")
            fields[key] = value
        return int(fields["X"]), int(fields["Y"])

    def events(self, count=1, timeout=2.0):
        """Collect at least ``count`` button events, ignoring other X events."""
        result = []
        deadline = time.monotonic() + timeout
        while True:
            while self.lib.XPending(self.display):
                event = _XEvent()
                self.lib.XNextEvent(self.display, C.byref(event))
                if event.type in (BUTTON_PRESS, BUTTON_RELEASE, MOTION_NOTIFY):
                    button = event.button
                    kind = {BUTTON_PRESS: "press", BUTTON_RELEASE: "release",
                            MOTION_NOTIFY: "move"}[event.type]
                    result.append(InputEvent(kind, button.x, button.y,
                                             button.x_root, button.y_root, button.button))
            buttons = [event for event in result if event.kind != "move"]
            if len(buttons) >= count:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if not select.select([self.fd], [], [], remaining)[0]:
                break
        return result

    def close(self):
        if getattr(self, "display", None):
            self.lib.XFreeGC(self.display, self.gc)
            self.lib.XDestroyWindow(self.display, self.window)
            self.lib.XSync(self.display, 0)
            self.lib.XCloseDisplay(self.display)
            self.display = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
