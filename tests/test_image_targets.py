"""Synthetic screenshot-target tests; no display, GTK or gi required."""
import unittest

from macro_targets import Pixels, locate_color, locate_points


class ImageTargets(unittest.TestCase):
    def test_missing_target_is_not_detected(self):
        self.assertIsNone(locate_color(Pixels(), (255, 128, 0)))

    def test_rgb_and_rgba_target_center_with_padded_rows(self):
        for channels in (3, 4):
            with self.subTest(channels=channels):
                pixels = Pixels(channels)
                color = bytes((255, 128, 0)) + (b"\xff" if channels == 4 else b"")
                for y in range(2, 5):
                    for x in range(3, 6):
                        pos = y * pixels.stride + x * channels
                        pixels.data[pos:pos + channels] = color
                self.assertEqual(locate_color(pixels, (255, 128, 0)), (4, 3))

    def test_padding_and_unaligned_bytes_are_not_targets(self):
        pixels = Pixels()
        pixels.data[1:4] = bytes((255, 128, 0))
        pixels.data[24:27] = bytes((255, 128, 0))
        self.assertIsNone(locate_color(pixels, (255, 128, 0)))

    def test_targets_at_all_four_edges_including_origin(self):
        for x, y in ((0, 0), (6, 0), (0, 4), (6, 4)):
            with self.subTest(x=x, y=y):
                pixels = Pixels().rectangle(x, y, 2, 2)
                self.assertEqual(locate_color(pixels, (255, 128, 0)), (x, y))

    def test_single_pixel_and_thin_targets(self):
        for width, height in ((1, 1), (1, 5), (7, 1)):
            with self.subTest(width=width, height=height):
                pixels = Pixels().rectangle(1, 1, width, height)
                self.assertEqual(locate_color(pixels, (255, 128, 0)),
                                 (1 + (width - 1) // 2, 1 + (height - 1) // 2))

    def test_near_color_distractors_are_not_matches(self):
        for color in ((254, 128, 0), (255, 127, 0), (255, 128, 1)):
            with self.subTest(color=color):
                self.assertIsNone(locate_color(Pixels().rectangle(1, 1, 3, 3, color), (255, 128, 0)))

    def test_different_colored_icons_are_detected_independently(self):
        pixels = Pixels(width=20, height=12).rectangle(1, 1, 3, 3)
        pixels.rectangle(12, 6, 5, 4, (17, 200, 80))
        self.assertEqual(locate_color(pixels, (255, 128, 0)), (2, 2))
        self.assertEqual(locate_color(pixels, (17, 200, 80)), (14, 7))

    def test_transparent_color_is_not_a_visible_target(self):
        pixels = Pixels(channels=4).rectangle(1, 1, 3, 3, alpha=0)
        self.assertIsNone(locate_color(pixels, (255, 128, 0)))

    def test_duplicate_targets_do_not_produce_a_click_between_them(self):
        pixels = Pixels(width=20).rectangle(1, 1, 3, 3).rectangle(15, 1, 3, 3)
        self.assertIsNone(locate_color(pixels, (255, 128, 0)))

    def test_partial_rows_are_not_treated_as_a_complete_button(self):
        pixels = Pixels().rectangle(1, 1, 5, 4)
        pixels.rectangle(3, 2, 1, 1, (0, 0, 0))
        self.assertIsNone(locate_color(pixels, (255, 128, 0)))

    def test_solid_stepped_edge_from_downsampling_is_accepted(self):
        pixels = Pixels().rectangle(1, 1, 4, 4)
        pixels.rectangle(1, 1, 1, 1, (0, 0, 0))
        self.assertEqual(locate_color(pixels, (255, 128, 0)), (2, 2))

    def test_vertically_separated_duplicates_are_rejected(self):
        pixels = Pixels(height=12).rectangle(1, 1, 3, 3).rectangle(1, 8, 3, 3)
        self.assertIsNone(locate_color(pixels, (255, 128, 0)))

    def test_diagonally_disconnected_regions_are_rejected(self):
        pixels = Pixels().rectangle(0, 0, 2, 2).rectangle(4, 2, 2, 2)
        self.assertIsNone(locate_color(pixels, (255, 128, 0)))

    def test_center_outside_the_target_is_not_clicked(self):
        points = [(x, 0) for x in range(11)] + [(0, 1), (0, 2)]
        self.assertIsNone(locate_points(points))
        self.assertEqual(locate_points([(x, 0) for x in range(11)] + [(x, 1) for x in range(11)]),
                         (5, 0))

    def test_repeated_detection_follows_moved_target_not_previous_coordinates(self):
        for x in range(6):
            pixels = Pixels().rectangle(x, 2, 3, 3)
            self.assertEqual(locate_color(pixels, (255, 128, 0)), (x + 1, 3))

    def test_target_absence_after_previous_detection_is_not_cached(self):
        self.assertIsNotNone(locate_color(Pixels().rectangle(1, 1, 3, 3), (255, 128, 0)))
        self.assertIsNone(locate_color(Pixels(), (255, 128, 0)))


if __name__ == "__main__":
    unittest.main()
