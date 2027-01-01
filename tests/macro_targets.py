"""Screenshot target detection used by the macro click tests.

The 1.0.0 tree forwards input through native TigerVNC and has no viewer pixel
code, so the detector lives in the test harness.  locate_color models the
"find this exact colour, refuse anything ambiguous" rule that screenshot
macros rely on: a click is only returned when every matching pixel belongs to
one solid, connected block and the block's bounding-box centre is itself a
target pixel.
"""


def locate_points(points):
    """Return the centre of one solid target, or None when the match is ambiguous."""
    if not points:
        return None
    xs, ys = zip(*points)
    left, right, top, bottom = min(xs), max(xs), min(ys), max(ys)
    rows = {}
    for x, y in points:
        rows.setdefault(y, []).append(x)
    if len(rows) != bottom - top + 1:
        return None
    previous = None
    for row in rows.values():
        if len(row) != row[-1] - row[0] + 1:
            return None
        if previous is not None and (row[0] > previous[-1] or row[-1] < previous[0]):
            return None
        previous = row
    center = (left + right) // 2, (top + bottom) // 2
    return center if center[0] in rows[center[1]] else None


def locate_color(pixbuf, color):
    """Return the centre of the sole exact (r, g, b) target in a Gdk-like pixbuf."""
    data = bytes(pixbuf.get_pixels())
    stride, channels = pixbuf.get_rowstride(), pixbuf.get_n_channels()
    needle = bytes(color) + (b"\xff" if channels == 4 else b"")
    points = []
    for y in range(pixbuf.get_height()):
        row = data[y * stride:y * stride + pixbuf.get_width() * channels]
        start = 0
        while (pos := row.find(needle, start)) >= 0:
            if pos % channels == 0:
                points.append((pos // channels, y))
            start = pos + 1
    return locate_points(points)


class Pixels:
    """Minimal stand-in for GdkPixbuf: padded rows, 3 or 4 channels."""

    def __init__(self, channels=3, width=8, height=6):
        self.channels = channels
        self.width, self.height = width, height
        self.stride = width * channels + 4
        self.data = bytearray(self.stride * height)

    def fill(self, color=(0, 0, 0), alpha=255):
        value = (bytes(color) + (bytes([alpha]) if self.channels == 4 else b"")) * self.width
        for y in range(self.height):
            pos = y * self.stride
            self.data[pos:pos + len(value)] = value
        return self

    def rectangle(self, x, y, width, height, color=(255, 128, 0), alpha=255):
        value = bytes(color) + (bytes([alpha]) if self.channels == 4 else b"")
        for row in range(y, y + height):
            for col in range(x, x + width):
                pos = row * self.stride + col * self.channels
                self.data[pos:pos + self.channels] = value
        return self

    def get_pixels(self):
        return self.data

    def get_rowstride(self):
        return self.stride

    def get_n_channels(self):
        return self.channels

    def get_height(self):
        return self.height

    def get_width(self):
        return self.width
