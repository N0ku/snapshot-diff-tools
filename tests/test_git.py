import csv
import os
import shutil
import subprocess
import tempfile
import unittest

from helpers import opaque, random_rgba, reencode, run_main
import snapdiff
import snaplib
import snapsheet

SIZE = 12


@unittest.skipUnless(shutil.which("git"), "needs git")
class GitModeTest(unittest.TestCase):
    """A throwaway repository with three tagged versions: v1, v2 and v3."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = os.path.join(os.path.realpath(folder.name), "repo")
        self.out = os.path.join(os.path.realpath(folder.name), "out")
        os.makedirs(os.path.join(self.repo, "shots"))
        os.makedirs(os.path.join(self.repo, "broken"))
        os.makedirs(self.out)
        self.report = os.path.join(self.out, "report.tsv")
        self.git("init", "-q", "-b", "main")

        pixels = opaque(random_rgba(SIZE, SIZE, seed=5))
        strong = bytearray(pixels)
        strong[0] = (strong[0] + 128) % 256
        tiny = bytearray(pixels)
        tiny[4] ^= 1

        self.save("shots/strong.png", snaplib.encode_png(SIZE, SIZE, pixels))
        self.save("shots/tiny.png", snaplib.encode_png(SIZE, SIZE, pixels))
        self.save("shots/same.png", snaplib.encode_png(SIZE, SIZE, pixels))
        self.save("shots/resized.png", snaplib.encode_png(SIZE, SIZE, pixels))
        self.save("shots/deleted.png", snaplib.encode_png(SIZE, SIZE, pixels))
        self.save("shots/untouched.png", snaplib.encode_png(SIZE, SIZE, pixels))
        self.save("broken/bad.png", snaplib.encode_png(SIZE, SIZE, pixels))
        self.commit("v1")

        self.save("shots/strong.png", snaplib.encode_png(SIZE, SIZE, bytes(strong)))
        self.save("shots/tiny.png", snaplib.encode_png(SIZE, SIZE, bytes(tiny)))
        self.save("shots/same.png", reencode(SIZE, SIZE, pixels))
        self.save("shots/resized.png", snaplib.encode_png(SIZE, SIZE // 2, pixels[:SIZE * SIZE * 2]))
        self.save("shots/added.png", snaplib.encode_png(SIZE, SIZE, pixels))
        os.remove(os.path.join(self.repo, "shots", "deleted.png"))
        self.save("broken/bad.png", b"this is not an image")
        self.commit("v2")

        self.save("shots/strong.png", snaplib.encode_png(SIZE // 2, SIZE, pixels[:SIZE * SIZE * 2]))
        self.commit("v3")

    def git(self, *args):
        identity = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]
        subprocess.run(["git", "-C", self.repo, *identity, *args], check=True, capture_output=True)

    def save(self, path, data):
        with open(os.path.join(self.repo, *path.split("/")), "wb") as f:
            f.write(data)

    def commit(self, tag):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", tag)
        self.git("tag", tag)

    def rows(self):
        with open(self.report, encoding="utf-8", newline="") as f:
            return {row["path"]: row for row in csv.DictReader(f, delimiter="\t")}

    def snapdiff(self, *args, repo=None):
        return run_main(snapdiff.main, repo or self.repo, "--out", self.report, *args)

    def test_report_between_two_refs(self):
        code, out, err = self.snapdiff("--base", "v1", "--head", "v2", "--pattern", "shots/*.png")
        self.assertEqual((code, err), (0, ""))
        rows = self.rows()
        self.assertEqual(
            {path: row["status"] for path, row in rows.items()},
            {
                "shots/strong.png": "CHANGED", "shots/tiny.png": "CHANGED", "shots/same.png": "SAME",
                "shots/resized.png": "SIZE", "shots/added.png": "ADDED", "shots/deleted.png": "DELETED",
            },
        )
        strong = rows["shots/strong.png"]
        self.assertEqual((strong["bytes_changed"], strong["pixels_changed"], strong["max_delta"]), ("1", "1", "128"))
        self.assertEqual((strong["pixels_changed_pct"], strong["pixels_strong_pct"]), ("0.694", "0.694"))
        self.assertEqual(rows["shots/tiny.png"]["pixels_strong_pct"], "0.000")
        self.assertEqual(rows["shots/same.png"]["bytes_changed"], "0")
        self.assertEqual((rows["shots/resized.png"]["size_before"], rows["shots/resized.png"]["size_after"]), ("12x12", "12x6"))
        self.assertIn("6 images listed, 2 changed", out)

    def test_unreadable_image_is_reported_and_the_batch_goes_on(self):
        code, _out, err = self.snapdiff("--base", "v1", "--head", "v2")
        self.assertEqual(code, 2)
        rows = self.rows()
        self.assertEqual(rows["broken/bad.png"]["status"], "ERROR")
        self.assertTrue(rows["broken/bad.png"]["note"])
        self.assertEqual(rows["shots/strong.png"]["status"], "CHANGED")
        self.assertIn("snapdiff: broken/bad.png:", err)
        self.assertNotIn("Traceback", err)

    def test_limits(self):
        only = ("--base", "v1", "--head", "v2", "--pattern")
        self.assertEqual(self.snapdiff(*only, "shots/tiny.png", "--max-strong", "0")[0], 0)
        self.assertEqual(self.snapdiff(*only, "shots/strong.png", "--max-strong", "0")[0], 1)
        self.assertEqual(self.snapdiff(*only, "shots/strong.png", "--max-changed", "1")[0], 0)
        self.assertEqual(self.snapdiff(*only, "shots/resized.png", "--max-changed", "100")[0], 1)

    def test_working_tree_from_a_subfolder(self):
        self.git("checkout", "-q", "v2")
        pixels = opaque(random_rgba(SIZE, SIZE, seed=9))
        self.save("shots/untouched.png", snaplib.encode_png(SIZE, SIZE, pixels))
        code, _out, err = self.snapdiff("--base", "HEAD", repo=os.path.join(self.repo, "shots"))
        self.assertEqual((code, err), (0, ""))
        self.assertEqual({path: row["status"] for path, row in self.rows().items()}, {"shots/untouched.png": "CHANGED"})

    def test_nothing_changed(self):
        code, out, _ = self.snapdiff("--base", "v1", "--head", "v1")
        self.assertEqual(code, 0)
        self.assertIn("No image differs", out)
        self.assertEqual(self.rows(), {})

    def test_fatal_errors_exit_2(self):
        cases = {
            "unknown ref": self.snapdiff("--base", "nope", "--head", "v2"),
            "ref that looks like an option": self.snapdiff("--base=--output=x", "--head", "v2"),
            "not a repository": self.snapdiff("--base", "v1", repo=self.out),
            "report in a missing folder": run_main(
                snapdiff.main, self.repo, "--base", "v1", "--head", "v2", "--out", os.path.join(self.out, "no", "r.tsv")
            ),
        }
        for name, (code, _out, err) in cases.items():
            with self.subTest(name):
                self.assertEqual(code, 2)
                self.assertTrue(err.startswith("snapdiff: error: "), err)
                self.assertNotIn("Traceback", err)

    def test_sheets(self):
        self.snapdiff("--base", "v1", "--head", "v2", "--pattern", "shots/*.png")
        sheets = os.path.join(self.out, "sheets")
        code, out, err = run_main(snapsheet.main, self.repo, self.report, "--base", "v1", "--head", "v2", "--out", sheets)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(sorted(os.listdir(sheets)), ["01-strong.png", "02-tiny.png"])
        self.assertIn("100.0%", out)

        only_top = os.path.join(self.out, "top")
        run_main(snapsheet.main, self.repo, self.report, "--base", "v1", "--head", "v2", "--out", only_top, "--top", "1")
        self.assertEqual(os.listdir(only_top), ["01-strong.png"])

        code, out, _ = run_main(snapsheet.main, self.repo, self.report, "--base", "v1", "--head", "v2", "--min", "50")
        self.assertEqual(code, 0)
        self.assertIn("No image matches", out)

    def test_sheets_with_other_refs_skip_instead_of_crashing(self):
        self.snapdiff("--base", "v1", "--head", "v2", "--pattern", "shots/*.png")
        sheets = os.path.join(self.out, "sheets")
        code, _out, err = run_main(snapsheet.main, self.repo, self.report, "--base", "v1", "--head", "v3", "--out", sheets)
        self.assertEqual(code, 2)
        self.assertIn("shots/strong.png: skipped: size differs", err)
        self.assertEqual(os.listdir(sheets), ["02-tiny.png"])

    def test_bad_reports_exit_2(self):
        def sheets_from(text):
            with open(self.report, "w", encoding="utf-8") as f:
                f.write(text)
            return run_main(snapsheet.main, self.repo, self.report, "--base", "v1")

        cases = {
            "missing": run_main(snapsheet.main, self.repo, os.path.join(self.out, "missing.tsv"), "--base", "v1"),
            "empty": sheets_from(""),
            "other columns": sheets_from("a\tb\n1\t2\n"),
            "bad number": sheets_from("path\tstatus\tpixels_changed_pct\nx.png\tCHANGED\tlots\n"),
        }
        for name, (code, _out, err) in cases.items():
            with self.subTest(name):
                self.assertEqual(code, 2)
                self.assertTrue(err.startswith("snapsheet: error: "), err)
        self.assertIn("line 2", cases["bad number"][2])

    @unittest.skipIf(os.name == "nt", "Windows file names cannot contain a tab")
    def test_file_name_with_a_tab(self):
        pixels = bytearray(opaque(random_rgba(SIZE, SIZE, seed=5)))
        self.save("shots/we\tird.png", snaplib.encode_png(SIZE, SIZE, bytes(pixels)))
        self.commit("v4")
        pixels[0] ^= 0xFF
        self.save("shots/we\tird.png", snaplib.encode_png(SIZE, SIZE, bytes(pixels)))
        self.commit("v5")
        self.assertEqual(self.snapdiff("--base", "v4", "--head", "v5")[0], 0)
        self.assertEqual(list(self.rows()), ["shots/we\tird.png"])
        sheets = os.path.join(self.out, "sheets")
        code, _out, _err = run_main(snapsheet.main, self.repo, self.report, "--base", "v4", "--head", "v5", "--out", sheets)
        self.assertEqual(code, 0)
        self.assertEqual(os.listdir(sheets), ["01-we-ird.png"])


if __name__ == "__main__":
    unittest.main()
