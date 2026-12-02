# snapshot-diff-tools

Measure how many bytes of pixel data differ between two images.

Three small commands, written for reviewing reference images of snapshot tests (Paparazzi, Roborazzi, screenshots) after they were re-recorded, and usable on any pair of images:

- `snapcmp` compares two image files.
- `snapdiff` compares every image that changed between two versions of a git repository.
- `snapsheet` draws a before | after | difference sheet for the images that changed the most.

![Example sheet: the old image, the new image, and the map of differing pixels](docs/example-sheet.png)

## What is measured

Both images are decoded to 8-bit RGBA, and the decoded bytes are compared one by one. The result therefore does not depend on how the files are compressed or on their metadata: a PNG saved again with other settings but the same pixels counts as identical.

For each pair you get:

- the number of **bytes** that differ (one byte per channel, four per pixel);
- the number of **pixels** with at least one differing byte;
- those pixels split by their largest channel difference: 1-2 levels, 3 up to the threshold, and the threshold or more (16 levels out of 255 by default);
- the largest channel difference found.

## Install

On macOS there is nothing to install: clone the repository and run the scripts with the system Python. Images are decoded with `sips`, which ships with macOS.

```bash
git clone https://github.com/N0ku/snapshot-diff-tools.git
```

```bash
python3 snapshot-diff-tools/snapcmp.py before.png after.png
```

On Linux and Windows, or to get the commands on your `PATH`, install with pip. This also installs Pillow, which decodes the images there.

```bash
python3 -m pip install git+https://github.com/N0ku/snapshot-diff-tools.git
```

Requirements: Python 3.9 or later, and git for `snapdiff` and `snapsheet`.

The examples below use the installed command names. From a clone, replace `snapcmp` with `python3 path/to/snapcmp.py`, and likewise for the other two.

## Compare two images

```bash
snapcmp before.png after.png
```

```
before.png vs after.png: 240x150, decoder sips
bytes differing:   3270 / 144000  (2.271%)
pixels differing:  1375 / 36000  (3.819%)
  delta 1-2:       851
  delta 3-15:      4
  delta >= 16:     520  (1.444%)
max channel delta: 219
```

| Option | Role |
|---|---|
| `--sheet OUT.png` | also write the before \| after \| difference sheet |
| `--threshold N` | channel difference, out of 255, from which a pixel counts as strong (default 16) |
| `--max-changed PCT` | exit 1 only if more than PCT % of the pixels differ |
| `--max-strong PCT` | exit 1 only if more than PCT % of the pixels differ by the threshold or more |
| `-q` | print nothing, only set the exit status |
| `--decoder` | `auto` (default), `pillow` or `sips` |

Exit status, as with `cmp`: 0 if the pixels are identical, 1 if they differ, 2 on error. With `--max-changed` or `--max-strong`, the status is 1 only when a limit is exceeded, which makes the command usable as a check in a script:

```bash
snapcmp expected.png actual.png --max-strong 0.1 -q || echo "visible change"
```

Images of different dimensions are reported as such and always give status 1.

## Compare two versions of a git repository

```bash
snapdiff PATH_TO_REPO --base HEAD~1 --head HEAD
```

| Option | Role |
|---|---|
| `--base REF` | version holding the old images (required) |
| `--head REF` | version holding the new images; without it, the working tree |
| `--pattern` | images to compare, `*.png` by default (in every folder) |
| `--out` | report file, `snapdiff.tsv` by default |
| `--threshold`, `--max-changed`, `--max-strong`, `--decoder` | as for `snapcmp` |

Common cases:

```bash
# The last commit against the one before it
snapdiff ~/code/my-repo --base HEAD~1 --head HEAD

# Images re-recorded but not committed yet
snapdiff ~/code/my-repo --base HEAD

# A branch against main, for one module only
snapdiff ~/code/my-repo --base origin/main --head my-branch --pattern 'button/*.png'
```

The command prints how the images are spread by share of changed pixels, and writes a tab-separated report with one line per image:

| Column | Content |
|---|---|
| `path` | path of the image in the repository |
| `status` | `CHANGED`, `SAME`, `SIZE`, `ADDED`, `DELETED` or `ERROR` |
| `size_before`, `size_after` | dimensions before and after |
| `bytes_changed` | number of pixel bytes that differ |
| `pixels_changed` | number of pixels with at least one differing byte |
| `pixels_changed_pct` | the same, as a share of the image |
| `pixels_strong_pct` | share of pixels that differ by the threshold or more |
| `max_delta` | largest channel difference |
| `note` | reason of an `ERROR` |

`SAME` means the file changed but its pixels did not. `SIZE` means the dimensions changed, so the pixels were not compared. An image that cannot be read is reported as `ERROR` and the others are still measured.

Exit status: 0 on success, 1 if `--max-changed` or `--max-strong` was given and an image exceeds it (a `SIZE` image always does), 2 on error or if an image could not be read.

## Look at the differences

```bash
snapsheet PATH_TO_REPO snapdiff.tsv --base HEAD~1 --head HEAD --min 5
```

| Option | Role |
|---|---|
| `--base`, `--head` | the same as for `snapdiff` |
| `--min PCT` | only images with at least PCT % of changed pixels |
| `--top N` | only the N most changed images |
| `--threshold N` | channel difference from which a pixel is red (default 16) |
| `--out` | folder of the sheets, `sheets` by default |

Each sheet shows the old image on the left, the new one in the middle, and the difference map on the right:

- light gray: identical pixel;
- orange: difference below the threshold;
- red: difference of the threshold or more.

The command also prints, for each image, how its changed pixels are split between the three classes, and the largest difference.

## Reading the results

- Many changed pixels, nearly all by 1 or 2 levels: a change of rendering engine, rounding or anti-aliasing. Invisible to the eye.
- Red concentrated on the outline of text and shapes: different anti-aliasing.
- Solid red areas, or shapes that moved between before and after: a real visual change, worth a look.
- `SIZE`: the image changed dimensions, so the layout or the device configuration changed.

## Decoders

Pillow is used when it is installed, otherwise `sips` on macOS. The decoder in use is printed with the results, and both sides of a comparison always go through the same one.

The colour stored under fully transparent pixels is ignored (read as zero): it cannot be seen, and `sips` discards it on some versions of macOS. With that rule, the two decoders return exactly the same bytes for 8-bit PNG files (grayscale, RGB, RGBA); the test suite checks it. They differ on these points:

- palette (indexed) PNG files need Pillow: `sips` cannot convert them;
- colour profiles embedded in a file may be applied differently, so compare results obtained with the same decoder.

## Limits

- Images of different dimensions are not compared pixel by pixel.
- 16-bit images are reduced to 8 bits per channel (the high byte) before comparison.
- The alpha channel counts like the others, except that the colour under a fully transparent pixel is ignored.
- `snapdiff` does not see files that git does not track (new and never added).
- Git LFS files are compared when `git lfs` is installed and the objects are present locally; otherwise they are reported as `ERROR`.
- On macOS without Pillow, each image costs two `sips` processes: count about half a minute for 500 images of 562 x 1000 pixels on a recent Mac.

## Development

The tests use only the standard library and generate their own images:

```bash
python3 -m unittest discover tests
```

They run against every decoder available on the machine. Set `SNAP_EXPECT_DECODERS=pillow,sips` to make a missing decoder a failure.

## License

MIT, see [LICENSE](LICENSE).
