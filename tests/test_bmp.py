import struct
import unittest

import helpers  # noqa: F401  (puts the project on sys.path)
import snaplib


def make_bmp(width, height, bits, rows, top_down=False, masks=None, header_size=40):
    """Build a BMP from rows of raw pixel bytes given top to bottom."""
    step = bits // 8
    padding = b"\x00" * (-(width * step) % 4)
    ordered = rows if top_down else rows[::-1]
    body = b"".join(row + padding for row in ordered)
    extra = b""
    if masks:
        extra = struct.pack("<IIII", *masks) + b"\x00" * (header_size - 56)
    offset = 14 + 40 + len(extra)
    header = struct.pack(
        "<IiiHHIIiiII", header_size, width, -height if top_down else height, 1, bits,
        3 if masks else 0, len(body), 2835, 2835, 0, 0,
    )
    return b"BM" + struct.pack("<IHHI", offset + len(body), 0, 0, offset) + header + extra + body


class ParseBmpTest(unittest.TestCase):
    def test_24_bit_bottom_up_with_padding(self):
        for width in (1, 2, 3, 4, 5):
            with self.subTest(width=width):
                rows = [bytes(b for x in range(width) for b in (x + 10 * y, 100 + x, 200 + y)) for y in range(3)]
                got_w, got_h, rgba = snaplib.parse_bmp(make_bmp(width, 3, 24, rows))
                expected = b"".join(
                    bytes([200 + y, 100 + x, x + 10 * y, 255]) for y in range(3) for x in range(width)
                )
                self.assertEqual((got_w, got_h, rgba), (width, 3, expected))

    def test_24_bit_top_down(self):
        rows = [bytes([1, 2, 3, 4, 5, 6]), bytes([7, 8, 9, 10, 11, 12])]
        _, _, rgba = snaplib.parse_bmp(make_bmp(2, 2, 24, rows, top_down=True))
        self.assertEqual(rgba, bytes([3, 2, 1, 255, 6, 5, 4, 255, 9, 8, 7, 255, 12, 11, 10, 255]))

    def test_32_bit_without_masks_is_opaque(self):
        rows = [bytes([1, 2, 3, 0, 4, 5, 6, 77])]
        _, _, rgba = snaplib.parse_bmp(make_bmp(2, 1, 32, rows))
        self.assertEqual(rgba, bytes([3, 2, 1, 255, 6, 5, 4, 255]))

    def test_32_bit_standard_masks(self):
        # What sips writes for images with alpha: BGRA, top-down, 124-byte header.
        masks = (0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)
        rows = [bytes([1, 2, 3, 40, 5, 6, 7, 0]), bytes([9, 10, 11, 255, 13, 14, 15, 128])]
        _, _, rgba = snaplib.parse_bmp(make_bmp(2, 2, 32, rows, top_down=True, masks=masks, header_size=124))
        self.assertEqual(rgba, bytes([3, 2, 1, 40, 7, 6, 5, 0, 11, 10, 9, 255, 15, 14, 13, 128]))

    def test_32_bit_swapped_masks(self):
        masks = (0x000000FF, 0x0000FF00, 0x00FF0000, 0xFF000000)  # stored as RGBA
        rows = [bytes([1, 2, 3, 4])]
        _, _, rgba = snaplib.parse_bmp(make_bmp(1, 1, 32, rows, masks=masks, header_size=124))
        self.assertEqual(rgba, bytes([1, 2, 3, 4]))

    def test_rejects_what_it_cannot_read(self):
        good = make_bmp(2, 2, 24, [bytes(6), bytes(6)])
        palette = bytearray(good)
        struct.pack_into("<H", palette, 28, 8)
        compressed = bytearray(good)
        struct.pack_into("<I", compressed, 30, 1)
        odd_mask = make_bmp(1, 1, 32, [bytes(4)], masks=(0x00F00000, 0xFF00, 0xFF, 0), header_size=124)
        cases = {
            "empty": b"",
            "not a bmp": b"PNG" + bytes(60),
            "truncated": good[:-3],
            "palette": bytes(palette),
            "compressed": bytes(compressed),
            "odd mask": odd_mask,
        }
        for name, data in cases.items():
            with self.subTest(name), self.assertRaises(snaplib.ImageError):
                snaplib.parse_bmp(data)


if __name__ == "__main__":
    unittest.main()
