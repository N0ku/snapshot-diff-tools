import operator
import random
import unittest

from helpers import random_rgba
import snaplib


def naive_compare(old, new, threshold):
    """The obvious per-pixel loop, as the reference for `snaplib.compare`."""
    tiny = medium = strong = worst = changed_bytes = 0
    classes = bytearray()
    for i in range(0, len(old), 4):
        deltas = [abs(old[i + c] - new[i + c]) for c in range(4)]
        changed_bytes += sum(1 for d in deltas if d)
        delta = max(deltas)
        worst = max(worst, delta)
        if delta == 0:
            classes.append(snaplib.SAME)
        elif delta >= threshold:
            strong += 1
            classes.append(snaplib.STRONG)
        elif delta <= 2:
            tiny += 1
            classes.append(snaplib.TINY)
        else:
            medium += 1
            classes.append(snaplib.MEDIUM)
    return changed_bytes, tiny, medium, strong, worst, bytes(classes)


class AbsDeltaTest(unittest.TestCase):
    def test_matches_naive_subtraction(self):
        rng = random.Random(7)
        chunk = snaplib._CHUNK
        for size in (0, 1, 3, 4, 257, chunk - 1, chunk, chunk + 1, 2 * chunk + 5):
            a = bytes(rng.getrandbits(8) for _ in range(min(size, 4096))) * (size // 4096 + 1)
            a = a[:size]
            b = a[::-1]
            with self.subTest(size=size):
                self.assertEqual(snaplib.abs_delta(a, b), bytes(map(abs, map(operator.sub, a, b))))

    def test_extreme_values(self):
        a = bytes([0, 255, 0, 255, 7, 7, 128, 127])
        b = bytes([255, 0, 0, 255, 8, 6, 127, 128])
        self.assertEqual(snaplib.abs_delta(a, b), bytes([255, 255, 0, 0, 1, 1, 1, 1]))

    def test_all_pairs(self):
        a = bytes(x for x in range(256) for _ in range(256))
        b = bytes(range(256)) * 256
        self.assertEqual(snaplib.abs_delta(a, b), bytes(abs(x - y) for x in range(256) for y in range(256)))

    def test_rejects_different_lengths(self):
        with self.assertRaises(ValueError):
            snaplib.abs_delta(b"ab", b"abc")


class CompareTest(unittest.TestCase):
    def test_matches_naive_loop(self):
        old = random_rgba(31, 17, seed=1)
        rng = random.Random(2)
        new = bytearray(old)
        for i in rng.sample(range(len(new)), 600):
            new[i] = max(0, min(255, new[i] + rng.choice((-40, -5, -2, -1, 1, 2, 3, 20, 255))))
        new = bytes(new)
        for threshold in (1, 2, 3, 4, 16, 255):
            with self.subTest(threshold=threshold):
                diff = snaplib.compare(old, new, threshold)
                changed_bytes, tiny, medium, strong, worst, classes = naive_compare(old, new, threshold)
                self.assertEqual(diff.total_bytes, len(old))
                self.assertEqual(diff.total_pixels, 31 * 17)
                self.assertEqual(diff.bytes_changed, changed_bytes)
                self.assertEqual((diff.tiny, diff.medium, diff.strong), (tiny, medium, strong))
                self.assertEqual(diff.pixels_changed, tiny + medium + strong)
                self.assertEqual(diff.max_delta, worst)
                self.assertEqual(diff.classes, classes)

    def test_identical_buffers(self):
        rgba = random_rgba(8, 8)
        diff = snaplib.compare(rgba, rgba)
        self.assertEqual((diff.bytes_changed, diff.pixels_changed, diff.max_delta), (0, 0, 0))

    def test_one_byte_in_alpha(self):
        old = bytes(4 * 100)
        new = bytearray(old)
        new[4 * 50 + 3] = 1
        diff = snaplib.compare(old, bytes(new))
        self.assertEqual((diff.bytes_changed, diff.pixels_changed, diff.tiny, diff.max_delta), (1, 1, 1, 1))


class ClearTransparentTest(unittest.TestCase):
    def test_only_fully_transparent_pixels_lose_their_colour(self):
        rgba = bytes([1, 2, 3, 0, 4, 5, 6, 1, 7, 8, 9, 255, 10, 11, 12, 0])
        self.assertEqual(
            snaplib.clear_transparent(rgba), bytes([0, 0, 0, 0, 4, 5, 6, 1, 7, 8, 9, 255, 0, 0, 0, 0])
        )

    def test_matches_naive_loop(self):
        rgba = random_rgba(40, 40, seed=11)
        expected = bytearray(rgba)
        for i in range(0, len(rgba), 4):
            if rgba[i + 3] == 0:
                expected[i:i + 3] = b"\x00\x00\x00"
        self.assertNotEqual(bytes(expected), rgba)
        self.assertEqual(snaplib.clear_transparent(rgba), bytes(expected))

    def test_opaque_image_is_returned_as_is(self):
        rgba = bytes([1, 2, 3, 255]) * 10
        self.assertIs(snaplib.clear_transparent(rgba), rgba)


class SheetTest(unittest.TestCase):
    def test_layout_and_colours(self):
        width, height = 3, 2
        old = bytes([10, 20, 30, 255]) * (width * height)
        new = bytearray(old)
        new[0] += 1          # pixel 0: tiny
        new[4 * 4] += 100    # pixel 4: strong
        new = bytes(new)
        diff = snaplib.compare(old, new, 16)
        sheet_w, sheet_h, sheet = snaplib.build_sheet(width, height, old, new, diff.classes)
        self.assertEqual((sheet_w, sheet_h), (3 * width + 2 * snaplib.GAP, height))
        self.assertEqual(len(sheet), sheet_w * sheet_h * 4)

        def pixel(x, y):
            start = (y * sheet_w + x) * 4
            return tuple(sheet[start:start + 4])

        map_x = 2 * (width + snaplib.GAP)
        self.assertEqual(pixel(0, 0), (10, 20, 30, 255))
        self.assertEqual(pixel(width, 0), snaplib.SEPARATOR_COLOR + (255,))
        self.assertEqual(pixel(width + snaplib.GAP, 0), (11, 20, 30, 255))
        self.assertEqual(pixel(map_x, 0), snaplib.SMALL_COLOR + (255,))
        self.assertEqual(pixel(map_x + 1, 0), snaplib.SAME_COLOR + (255,))
        self.assertEqual(pixel(map_x + 1, 1), snaplib.STRONG_COLOR + (255,))


class LabelTest(unittest.TestCase):
    def test_delta_labels(self):
        self.assertEqual(snaplib.delta_labels(16), ("1-2", "3-15", ">= 16"))
        self.assertEqual(snaplib.delta_labels(4), ("1-2", "3", ">= 4"))
        self.assertEqual(snaplib.delta_labels(3), ("1-2", None, ">= 3"))
        self.assertEqual(snaplib.delta_labels(2), ("1", None, ">= 2"))
        self.assertEqual(snaplib.delta_labels(1), (None, None, ">= 1"))

    def test_percent_never_hides_a_change(self):
        self.assertEqual(snaplib.percent(0, 1000), "0.000%")
        self.assertEqual(snaplib.percent(1, 10_000_000), "<0.001%")
        self.assertEqual(snaplib.percent(1, 4), "25.000%")


if __name__ == "__main__":
    unittest.main()
