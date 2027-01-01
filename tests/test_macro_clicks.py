"""Macro click tests on a disposable Xvfb display.

Screenshot macros locate the target first and only then move the pointer.  If
the detector sees no single solid target (occlusion, duplicate buttons, a
partial row) the macro must not click at all.  These tests exercise that rule
with real X11 pointer events, including small targets, every mouse button,
double-clicks and drags.
"""
import unittest

from click_harness import TemporaryDisplay, available
from macro_targets import locate_color

ORANGE = (255, 128, 0)
GREEN = (17, 200, 80)
BLUE = (30, 90, 220)


@unittest.skipUnless(available(), "needs Xvfb, xdotool and xdpyinfo")
class MacroClicks(unittest.TestCase):
    def setUp(self):
        self.display = TemporaryDisplay()
        self.display.__enter__()
        self.addCleanup(self.display.__exit__, None, None, None)

    def new_target(self):
        target = self.display.target()
        self.addCleanup(target.close)
        return target

    @staticmethod
    def detected_point(target, color):
        return locate_color(target.pixels(), color)

    def detected_click(self, target, color, button=1):
        point = self.detected_point(target, color)
        if point is not None:
            target.click(point, button)
        return point

    @staticmethod
    def clicks(events):
        return [event for event in events if event.kind != "move"]

    def assert_click(self, events, point, button):
        clicks = self.clicks(events)
        self.assertEqual([event.kind for event in clicks], ["press", "release"], clicks)
        for event in clicks:
            self.assertEqual((event.x, event.y), point, event)
            self.assertEqual(event.button, button, event)

    def test_small_target_center_is_clicked(self):
        target = self.new_target()
        target.button("small", 40, 40, 3, 3, ORANGE)
        point = self.detected_click(target, ORANGE)
        self.assertEqual(point, target.local_center("small"))
        self.assert_click(target.events(2), point, 1)

    def test_snapshot_reads_the_rendered_window_not_the_button_model(self):
        target = self.new_target()
        target.button("covered", 40, 40, 10, 10, ORANGE)
        target.cover(40, 40, 10, 10)
        self.assertIsNone(self.detected_click(target, ORANGE))
        self.assertEqual(target.events(1, timeout=0.4), [])

    def test_left_middle_and_right_buttons_are_delivered(self):
        target = self.new_target()
        for name, color, x in (("left", ORANGE, 50), ("middle", GREEN, 100),
                               ("right", BLUE, 150)):
            target.button(name, x, 40, 20, 16, color)
        for name, color, button in (("left", ORANGE, 1), ("middle", GREEN, 2),
                                    ("right", BLUE, 3)):
            with self.subTest(button=button):
                point = self.detected_click(target, color, button)
                self.assertEqual(point, target.local_center(name))
                self.assert_click(target.events(2), point, button)

    def test_double_click_delivers_two_press_release_pairs(self):
        target = self.new_target()
        target.button("double", 80, 120, 30, 24, ORANGE)
        point = self.detected_point(target, ORANGE)
        self.assertIsNotNone(point)
        target.click(point, 1, repeat=2)
        clicks = self.clicks(target.events(4))
        self.assertEqual([event.kind for event in clicks],
                         ["press", "release", "press", "release"], clicks)
        self.assertEqual({(event.x, event.y, event.button) for event in clicks},
                         {(point[0], point[1], 1)})

    def test_drag_presses_at_start_releases_at_end(self):
        target = self.new_target()
        target.button("slider", 50, 180, 260, 40, ORANGE)
        start = target.local_center("slider")
        end = (start[0] + 90, start[1] + 8)
        target.drag(start, end)
        events = target.events(2)
        clicks = self.clicks(events)
        self.assertEqual([event.kind for event in clicks], ["press", "release"], clicks)
        self.assertEqual((clicks[0].x, clicks[0].y), start)
        self.assertEqual((clicks[1].x, clicks[1].y), end)
        moves = [event for event in events if event.kind == "move"]
        self.assertTrue(moves, events)
        self.assertEqual((moves[-1].x, moves[-1].y), end)

    def test_occluded_target_is_not_clicked(self):
        target = self.new_target()
        target.button("occluded", 100, 100, 7, 7, ORANGE)
        target.cover(103, 103, 1, 1)
        before = target.pointer()
        point = locate_color(target.pixels(), ORANGE)
        if point is not None:
            target.click(point)
        self.assertIsNone(point)
        self.assertEqual(target.events(1, timeout=0.4), [])
        self.assertEqual(target.pointer(), before)

    def test_duplicate_buttons_are_not_clicked_between(self):
        target = self.new_target()
        target.button("one", 40, 40, 10, 10, ORANGE)
        target.button("two", 200, 40, 10, 10, ORANGE)
        before = target.pointer()
        point = self.detected_click(target, ORANGE)
        self.assertIsNone(point)
        self.assertEqual(target.events(1, timeout=0.4), [])
        self.assertEqual(target.pointer(), before)

    def test_partial_target_is_not_clicked(self):
        target = self.new_target()
        target.button("partial", 60, 60, 20, 12, ORANGE)
        target.cover(70, 60, 2, 12)
        before = target.pointer()
        point = locate_color(target.pixels(), ORANGE)
        if point is not None:
            target.click(point)
        self.assertIsNone(point)
        self.assertEqual(target.events(1, timeout=0.4), [])
        self.assertEqual(target.pointer(), before)

    def test_detector_follows_a_moved_button(self):
        target = self.new_target()
        for x in (40, 80, 120):
            target.button("moving", x, 100, 12, 12, ORANGE)
            point = self.detected_click(target, ORANGE)
            self.assertEqual(point, target.local_center("moving"))
            self.assert_click(target.events(2), point, 1)

    def test_another_window_covering_the_target_prevents_clicking(self):
        target = self.new_target()
        target.button("covered", 100, 100, 7, 7, ORANGE)
        blocker = self.display.target(x=200, y=200, width=10, height=10)
        self.addCleanup(blocker.close)
        self.assertIsNone(self.detected_click(target, ORANGE))
        self.assertEqual(target.events(1, timeout=0.4), [])


if __name__ == "__main__":
    unittest.main()
