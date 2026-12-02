import os
import tempfile
import unittest

from helpers import opaque, random_rgba, reencode, run_main
import snapcmp
import snaplib

WIDTH, HEIGHT = 20, 10


class SnapcmpTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.pixels = opaque(random_rgba(WIDTH, HEIGHT, seed=3))
        self.before = self.write("before.png", snaplib.encode_png(WIDTH, HEIGHT, self.pixels))

    def write(self, name, data):
        path = os.path.join(self.folder, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def changed(self, edits):
        """A copy of the reference image with {byte index: new value} applied."""
        pixels = bytearray(self.pixels)
        for index, value in edits.items():
            pixels[index] = value
        return self.write("after.png", snaplib.encode_png(WIDTH, HEIGHT, bytes(pixels)))

    def test_identical_files(self):
        code, out, _ = run_main(snapcmp.main, self.before, self.before)
        self.assertEqual(code, 0)
        self.assertIn("identical files, 20x10", out)

    def test_identical_pixels_in_different_files(self):
        after = self.write("after.png", reencode(WIDTH, HEIGHT, self.pixels))
        code, out, _ = run_main(snapcmp.main, self.before, after)
        self.assertEqual(code, 0)
        self.assertIn("identical pixels", out)

    def test_counts_bytes_and_pixels(self):
        # Pixel 0: two channels move by 1. Pixel 5: one channel moves by 100.
        edits = {0: self.pixels[0] ^ 1, 1: self.pixels[1] ^ 1, 20: (self.pixels[20] + 100) % 256}
        delta = abs(edits[20] - self.pixels[20])
        code, out, _ = run_main(snapcmp.main, self.before, self.changed(edits))
        self.assertEqual(code, 1)
        self.assertIn("bytes differing:   3 / 800  (0.375%)", out)
        self.assertIn("pixels differing:  2 / 200  (1.000%)", out)
        self.assertIn("delta 1-2:       1\n", out)
        self.assertIn("delta >= 16:     1  (0.500%)", out)
        self.assertIn(f"max channel delta: {delta}", out)

    def test_limits_decide_the_exit_status(self):
        after = self.changed({0: self.pixels[0] ^ 1})  # 1 pixel of 200, by one level
        self.assertEqual(run_main(snapcmp.main, self.before, after)[0], 1)
        self.assertEqual(run_main(snapcmp.main, self.before, after, "--max-changed", "0.5")[0], 0)
        self.assertEqual(run_main(snapcmp.main, self.before, after, "--max-changed", "0.4")[0], 1)
        self.assertEqual(run_main(snapcmp.main, self.before, after, "--max-strong", "0")[0], 0)
        self.assertEqual(run_main(snapcmp.main, self.before, after, "--max-strong", "0", "--threshold", "1")[0], 1)

    def test_quiet_prints_nothing(self):
        code, out, err = run_main(snapcmp.main, self.before, self.changed({0: self.pixels[0] ^ 1}), "-q")
        self.assertEqual((code, out, err), (1, "", ""))

    def test_size_mismatch(self):
        after = self.write("after.png", snaplib.encode_png(10, 10, self.pixels[:400]))
        code, out, _ = run_main(snapcmp.main, self.before, after, "--max-changed", "100")
        self.assertEqual(code, 1)
        self.assertIn("size differs, 20x10 vs 10x10", out)

    def test_sheet_is_written_in_a_new_folder(self):
        sheet = os.path.join(self.folder, "new", "sheet.png")
        code, out, _ = run_main(snapcmp.main, self.before, self.changed({0: self.pixels[0] ^ 1}), "--sheet", sheet)
        self.assertEqual(code, 1)
        self.assertIn(sheet, out)
        _label, decode = snaplib.pick_decoder()
        with open(sheet, "rb") as f:
            width, height, _ = decode(f.read())
        self.assertEqual((width, height), (3 * WIDTH + 2 * snaplib.GAP, HEIGHT))

    def test_errors_exit_2_without_traceback(self):
        cases = {
            "missing": os.path.join(self.folder, "missing.png"),
            "empty": self.write("empty.png", b""),
            "text": self.write("text.png", b"this is not an image"),
            "lfs": self.write("lfs.png", b"version https://git-lfs.github.com/spec/v1\noid sha256:0\nsize 1\n"),
        }
        for name, path in cases.items():
            for args in ((self.before, path), (path, self.before), (path, path)):
                with self.subTest(case=name, args=args):
                    code, out, err = run_main(snapcmp.main, *args)
                    self.assertEqual(code, 2)
                    self.assertEqual(out, "")
                    self.assertTrue(err.startswith("snapcmp: error: "), err)
                    self.assertNotIn("Traceback", err)

    def test_bad_options_exit_2(self):
        for option in (("--threshold", "0"), ("--threshold", "256"), ("--max-changed", "101"), ("--decoder", "x")):
            with self.subTest(option=option):
                self.assertEqual(run_main(snapcmp.main, self.before, self.before, *option)[0], 2)


if __name__ == "__main__":
    unittest.main()
