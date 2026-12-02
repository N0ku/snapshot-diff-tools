"""Check that each decoder returns the exact pixels stored in the file.

Set SNAP_EXPECT_DECODERS=pillow,sips to fail when an expected decoder is
missing, instead of silently testing fewer of them.
"""
import os
import unittest

from helpers import available_decoders, chunk, make_png, opaque, random_rgba
import snaplib

DECODERS = available_decoders()


def with_alpha(alphas):
    """Pixels covering every colour level, with the given alpha values in turn."""
    return bytes(
        value for i in range(256) for value in (i, 255 - i, (i * 7) % 256, alphas[i % len(alphas)])
    )


class DecoderTest(unittest.TestCase):
    def test_expected_decoders_are_present(self):
        expected = [name for name in os.environ.get("SNAP_EXPECT_DECODERS", "").split(",") if name]
        self.assertTrue(DECODERS, "no decoder available: install Pillow")
        for name in expected:
            self.assertIn(name, DECODERS)

    def assert_round_trip(self, width, height, rgba):
        png = snaplib.encode_png(width, height, rgba)
        for label, decode in DECODERS.items():
            with self.subTest(decoder=label):
                self.assertEqual(decode(png), (width, height, snaplib.clear_transparent(rgba)))

    def test_opaque_pixels(self):
        self.assert_round_trip(16, 16, with_alpha([255]))

    def test_alpha_channel(self):
        self.assert_round_trip(16, 16, with_alpha(list(range(256))))

    def test_colour_under_partial_alpha(self):
        self.assert_round_trip(16, 16, with_alpha([1, 127, 128, 254]))

    def test_colour_under_zero_alpha_is_ignored(self):
        png = snaplib.encode_png(16, 16, with_alpha([0]))
        for label, decode in DECODERS.items():
            with self.subTest(decoder=label):
                self.assertEqual(decode(png), (16, 16, bytes(16 * 16 * 4)))

    def test_odd_sizes(self):
        for width, height in ((1, 1), (3, 5), (7, 2), (13, 1)):
            with self.subTest(size=(width, height)):
                self.assert_round_trip(width, height, random_rgba(width, height, seed=width))
                self.assert_round_trip(width, height, opaque(random_rgba(width, height, seed=width)))

    def test_rgb_and_grayscale(self):
        rgb = make_png(3, 2, 2, 8, [bytes([1, 2, 3, 4, 5, 6, 7, 8, 9]), bytes([250, 251, 252, 0, 0, 0, 255, 255, 255])])
        rgb_pixels = bytes([1, 2, 3, 255, 4, 5, 6, 255, 7, 8, 9, 255, 250, 251, 252, 255, 0, 0, 0, 255, 255, 255, 255, 255])
        gray = make_png(3, 1, 0, 8, [bytes([0, 128, 255])])
        gray_pixels = bytes([0, 0, 0, 255, 128, 128, 128, 255, 255, 255, 255, 255])
        for label, decode in DECODERS.items():
            with self.subTest(decoder=label):
                self.assertEqual(decode(rgb), (3, 2, rgb_pixels))
                self.assertEqual(decode(gray), (3, 1, gray_pixels))

    def test_16_bit_keeps_the_high_byte(self):
        rgb16 = make_png(2, 1, 2, 16, [bytes([0x12, 0x34, 0x56, 0x78, 0x9A, 0xBC, 0xFF, 0xFF, 0x00, 0x00, 0x80, 0x00])])
        gray16 = make_png(2, 1, 0, 16, [bytes([0x12, 0x34, 0xFF, 0xFF])])
        for label, decode in DECODERS.items():
            with self.subTest(decoder=label):
                self.assertEqual(decode(rgb16), (2, 1, bytes([0x12, 0x56, 0x9A, 255, 255, 0, 0x80, 255])))
                self.assertEqual(decode(gray16), (2, 1, bytes([0x12, 0x12, 0x12, 255, 255, 255, 255, 255])))

    def test_palette_decodes_or_is_refused(self):
        palette = chunk(b"PLTE", bytes([255, 0, 0, 0, 255, 0, 0, 0, 255]))
        png = make_png(2, 2, 3, 8, [bytes([0, 1]), bytes([2, 0])], extra=palette)
        pixels = bytes([255, 0, 0, 255, 0, 255, 0, 255, 0, 0, 255, 255, 255, 0, 0, 255])
        for label, decode in DECODERS.items():
            with self.subTest(decoder=label):
                try:
                    self.assertEqual(decode(png), (2, 2, pixels))
                except snaplib.ImageError:
                    self.assertEqual(label, "sips", "only sips is known to refuse palette PNGs")

    def test_bad_input_is_an_image_error(self):
        png = snaplib.encode_png(4, 4, random_rgba(4, 4))
        cases = {
            "empty": b"",
            "lfs pointer": b"version https://git-lfs.github.com/spec/v1\noid sha256:0\nsize 1\n",
            "text": b"this is not an image",
            "header only": png[:40],
        }
        for label, decode in DECODERS.items():
            for name, data in cases.items():
                with self.subTest(decoder=label, case=name), self.assertRaises(snaplib.ImageError):
                    decode(data)

    @unittest.skipUnless(len(DECODERS) == 2, "needs both Pillow and sips")
    def test_decoders_agree_on_8_bit_png(self):
        for seed, (width, height) in enumerate(((16, 16), (5, 9), (64, 3))):
            for rgba in (random_rgba(width, height, seed), opaque(random_rgba(width, height, seed))):
                png = snaplib.encode_png(width, height, rgba)
                self.assertEqual(DECODERS["pillow"](png), DECODERS["sips"](png))


class PickDecoderTest(unittest.TestCase):
    def test_auto_prefers_pillow(self):
        label, _decode = snaplib.pick_decoder("auto")
        self.assertEqual(label, "pillow" if "pillow" in DECODERS else "sips")

    def test_missing_decoder_is_reported(self):
        for name in ("pillow", "sips"):
            if name not in DECODERS:
                with self.assertRaises(snaplib.ToolError):
                    snaplib.pick_decoder(name)


if __name__ == "__main__":
    unittest.main()
