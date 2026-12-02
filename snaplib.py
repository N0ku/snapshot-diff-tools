"""Shared code for snapcmp.py, snapdiff.py and snapsheet.py.

Standard library only. Images are decoded with Pillow when it is installed,
otherwise with `sips`, which ships with macOS.
"""
import argparse
import functools
import importlib.util
import io
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from collections import namedtuple

__version__ = "0.1.0"


class ToolError(Exception):
    """An error to report to the user as one line, without a traceback."""


class ImageError(ToolError):
    """One image cannot be read or decoded; a batch can skip it and go on."""


class GitError(ToolError):
    """git is missing, or refused a command."""


# --- Command line helpers ---------------------------------------------------

def run_cli(prog, body, argv):
    """Run `body(argv)` and turn expected failures into exit code 2."""
    try:
        return body(argv)
    except ToolError as error:
        message = str(error)
    except OSError as error:
        message = f"{error.strerror}: {error.filename}" if error.filename else str(error)
    except KeyboardInterrupt:
        return 130
    print(f"{prog}: error: {message}", file=sys.stderr)
    return 2


def _number_arg(convert, low, high):
    def parse(text):
        try:
            value = convert(text)
        except ValueError:
            value = None
        if value is None or not low <= value <= high:
            raise argparse.ArgumentTypeError(f"expected a number from {low} to {high}, got {text!r}")
        return value
    return parse


threshold_arg = _number_arg(int, 1, 255)
percent_arg = _number_arg(float, 0, 100)
count_arg = _number_arg(int, 1, sys.maxsize)


def add_common_arguments(parser):
    """Options shared by the three commands."""
    parser.add_argument(
        "--threshold", type=threshold_arg, default=16, metavar="N",
        help="a pixel is 'strong' when a channel differs by N levels or more, out of 255 (default: 16)",
    )
    parser.add_argument(
        "--decoder", choices=("auto", "pillow", "sips"), default="auto",
        help="image decoder: Pillow if installed, else sips on macOS (default: auto)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")


def add_limit_arguments(parser):
    """Options that turn a measure into a pass/fail check."""
    parser.add_argument(
        "--max-changed", type=percent_arg, metavar="PCT",
        help="exit 1 if more than PCT %% of the pixels differ",
    )
    parser.add_argument(
        "--max-strong", type=percent_arg, metavar="PCT",
        help="exit 1 if more than PCT %% of the pixels differ by --threshold or more",
    )


def over_limit(args, diff):
    """True if `diff` exceeds a limit given with --max-changed or --max-strong."""
    changed = 100 * diff.pixels_changed / diff.total_pixels
    strong = 100 * diff.strong / diff.total_pixels
    return (args.max_changed is not None and changed > args.max_changed) or (
        args.max_strong is not None and strong > args.max_strong
    )


def percent(part, total):
    """Format part/total as a percentage, never showing a nonzero share as zero."""
    value = 100 * part / total
    if 0 < value < 0.0005:
        return "<0.001%"
    return f"{value:.3f}%"


def delta_labels(threshold):
    """Labels of the three classes of changed pixels: (tiny, medium, strong).

    A label is None when the class is empty for this threshold.
    """
    def span(low, high):
        if low > high:
            return None
        return str(low) if low == high else f"{low}-{high}"

    return span(1, min(2, threshold - 1)), span(3, threshold - 1), f">= {threshold}"


# --- git --------------------------------------------------------------------

def git(repo, *args):
    """Run git in `repo` and return its standard output as bytes."""
    try:
        result = subprocess.run(["git", "-C", repo, *args], capture_output=True)
    except FileNotFoundError:
        raise GitError("git is not installed or not on PATH") from None
    if result.returncode:
        lines = result.stderr.decode(errors="replace").strip().splitlines()
        raise GitError(lines[-1] if lines else f"git {args[0]} failed")
    return result.stdout


def repo_root(repo):
    """Return the top-level folder of the repository that contains `repo`."""
    return os.fsdecode(git(repo, "rev-parse", "--show-toplevel")).rstrip("\n")


def check_ref(repo, ref):
    """Fail early, with a clear message, if `ref` does not name a version."""
    if ref.startswith("-"):
        raise GitError(f"invalid git ref: {ref}")
    try:
        git(repo, "rev-parse", "--verify", "--quiet", ref + "^{tree}")
    except GitError:
        raise GitError(f"unknown git ref: {ref}") from None


def changed_images(repo, base, head, pattern):
    """List (status, path) for images that differ between two versions.

    `head=None` compares `base` with the working tree. Status is the git
    letter: M (modified), A (added), D (deleted). Paths are relative to the
    top of the repository. Untracked files are not reported by git and are
    therefore not listed.
    """
    args = ["diff", "--name-status", "--no-renames", "-z", base]
    if head:
        args.append(head)
    parts = os.fsdecode(git(repo, *args, "--", pattern)).split("\0")
    return [(status, path) for status, path in zip(parts[0::2], parts[1::2]) if status]


def read_version(root, ref, path):
    """Return the bytes of `path` at git ref `ref`, or from the working tree if `ref` is None.

    `root` is the top of the repository, as returned by `repo_root`.
    """
    if ref is None:
        try:
            with open(os.path.join(root, path), "rb") as f:
                return f.read()
        except OSError as error:
            raise ImageError(f"cannot read file: {error.strerror}") from None
    try:
        # --filters applies the checkout filters, so Git LFS files come back as images.
        return git(root, "cat-file", "--filters", f"{ref}:{path}")
    except GitError as error:
        raise ImageError(f"cannot read {ref}:{path}: {error}") from None


# --- Decoding ---------------------------------------------------------------

def decode_pillow(data):
    """Decode an image with Pillow into (width, height, rgba_bytes), rows top to bottom."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
            if image.mode in ("I;16", "I;16L", "I;16B"):
                # 16-bit grayscale: keep the high byte, as for other 16-bit images.
                raw = image.tobytes()
                gray = raw[0::2] if image.mode == "I;16B" else raw[1::2]
                rgba = bytearray(b"\xff" * (width * height * 4))
                rgba[0::4] = rgba[1::4] = rgba[2::4] = gray
                return width, height, bytes(rgba)
            if image.mode[0] in "IF":
                raise ImageError(f"unsupported pixel format: {image.mode}")
            return width, height, image.convert("RGBA").tobytes()
    except ImageError:
        raise
    except Exception as error:  # Pillow raises many unrelated types on broken files
        raise ImageError(f"cannot decode image: {error}") from None


def decode_sips(data):
    """Decode an image with macOS `sips` into (width, height, rgba_bytes), rows top to bottom."""
    # A fresh folder per image: sips can exit 0 without writing anything, and a
    # reused output file would then be read as if it were this image.
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "in.png")
        bmp = os.path.join(tmp, "out.bmp")
        with open(src, "wb") as f:
            f.write(data)
        try:
            result = subprocess.run(["sips", "-s", "format", "bmp", src, "--out", bmp], capture_output=True)
        except FileNotFoundError:
            raise ToolError("sips is not available; install Pillow: python3 -m pip install pillow") from None
        if result.returncode or not os.path.isfile(bmp):
            raise ImageError("sips cannot decode it: not an image, or a format that needs Pillow (palette PNG)")
        with open(bmp, "rb") as f:
            return parse_bmp(f.read())


def parse_bmp(data):
    """Read an uncompressed 24- or 32-bit BMP into (width, height, rgba_bytes), rows top to bottom."""
    if len(data) < 54 or data[:2] != b"BM":
        raise ImageError("not a BMP file")
    offset = struct.unpack_from("<I", data, 10)[0]
    header_size, width, height, _planes, bits, compression = struct.unpack_from("<IiiHHI", data, 14)
    top_down = height < 0
    height = abs(height)
    if width <= 0 or height == 0:
        raise ImageError(f"invalid BMP dimensions: {width}x{height}")

    # Position of each channel inside a pixel; None means no alpha, so opaque.
    if bits in (24, 32) and compression == 0:
        red, green, blue, alpha = 2, 1, 0, None
    elif bits == 32 and compression == 3 and len(data) >= 70:
        positions = []
        for mask in struct.unpack_from("<IIII", data, 54):
            if mask not in (0xFF, 0xFF00, 0xFF0000, 0xFF000000, 0):
                raise ImageError(f"unsupported BMP channel mask: {mask:#x}")
            positions.append(mask.bit_length() // 8 - 1 if mask else None)
        red, green, blue, alpha = positions
        if header_size < 56:  # the alpha mask only exists in the larger headers
            alpha = None
        if None in (red, green, blue):
            raise ImageError("unsupported BMP channel masks")
    else:
        raise ImageError(f"unsupported BMP: {bits} bits per pixel, compression {compression}")

    step = bits // 8
    stride = (width * step + 3) & ~3
    if offset + stride * (height - 1) + width * step > len(data):
        raise ImageError("truncated BMP")
    if top_down and stride == width * step:
        body = data[offset:offset + stride * height]
    else:
        rows = range(height) if top_down else range(height - 1, -1, -1)
        body = b"".join(data[offset + y * stride:offset + y * stride + width * step] for y in rows)

    rgba = bytearray(b"\xff" * (width * height * 4))
    rgba[0::4] = body[red::step]
    rgba[1::4] = body[green::step]
    rgba[2::4] = body[blue::step]
    if alpha is not None:
        rgba[3::4] = body[alpha::step]
    return width, height, bytes(rgba)


_VISIBLE = b"\x00" + b"\xff" * 255


def clear_transparent(rgba):
    """Set the colour of fully transparent pixels to zero.

    That colour cannot be seen, and decoders disagree on it: Pillow returns
    what the file stores, while sips returns zero on some versions of macOS.
    """
    alpha = rgba[3::4]
    if 0 not in alpha:
        return rgba
    keep = int.from_bytes(alpha.translate(_VISIBLE), "big")
    out = bytearray(rgba)
    for channel in range(3):
        plane = int.from_bytes(rgba[channel::4], "big") & keep
        out[channel::4] = plane.to_bytes(len(alpha), "big")
    return bytes(out)


def pick_decoder(name="auto"):
    """Choose a decoder and return (label, decode).

    `decode(data)` returns (width, height, rgba_bytes) or raises ImageError.
    The colour of fully transparent pixels is returned as zero, see
    `clear_transparent`. Use the same decoder for both sides of a comparison.
    """
    backend = None
    if name in ("auto", "pillow") and importlib.util.find_spec("PIL") is not None:
        label, backend = "pillow", decode_pillow
    elif name in ("auto", "sips") and shutil.which("sips"):
        label, backend = "sips", decode_sips
    if backend is None:
        wanted = "no image decoder" if name == "auto" else f"decoder '{name}' is not"
        raise ToolError(f"{wanted} available; install Pillow: python3 -m pip install pillow")

    def decode(data):
        if not data:
            raise ImageError("empty file")
        if data.startswith(b"version https://git-lfs"):
            raise ImageError("Git LFS pointer, not an image (run: git lfs pull)")
        width, height, rgba = backend(data)
        if width <= 0 or height <= 0 or len(rgba) != width * height * 4:
            raise ImageError("decoder returned an inconsistent image")
        return width, height, clear_transparent(rgba)

    return label, decode


# --- Comparison -------------------------------------------------------------

Diff = namedtuple("Diff", "total_bytes bytes_changed total_pixels pixels_changed tiny medium strong max_delta classes")
Diff.__doc__ = """Result of `compare`.

tiny, medium and strong count the changed pixels by their largest channel
difference: 1-2 levels, 3 to threshold-1, and threshold or more. `classes`
holds one byte per pixel: SAME, TINY, MEDIUM or STRONG.
"""

# Class values are nested bit sets, so OR-ing the four channels of a pixel
# yields the class of its largest difference.
SAME, TINY, MEDIUM, STRONG = 0, 1, 3, 7

_CHUNK = 1 << 20


@functools.lru_cache(maxsize=4)
def _lanes(n):
    """Constants for `abs_delta`: n 16-bit lanes holding 0x0100, and holding 0x0001."""
    return int.from_bytes(b"\x01\x00" * n, "big"), int.from_bytes(b"\x00\x01" * n, "big")


def abs_delta(a, b):
    """Per-byte absolute difference |a - b| of two equal-length buffers, at C speed.

    Each byte is widened to a 16-bit lane of one big integer, so a whole chunk
    is subtracted in a few integer operations with no carry between lanes.
    """
    if len(a) != len(b):
        raise ValueError("buffers differ in length")
    out = []
    for start in range(0, len(a), _CHUNK):
        x = a[start:start + _CHUNK]
        y = b[start:start + _CHUNK]
        n = len(x)
        if x == y:
            out.append(bytes(n))
            continue
        wide = bytearray(2 * n)
        wide[1::2] = x
        big_x = int.from_bytes(wide, "big")
        wide[1::2] = y
        big_y = int.from_bytes(wide, "big")
        bias, one = _lanes(n)

        def positive_part(p, q):
            # Each lane holds p - q + 256, between 1 and 511; bit 8 is set when p >= q.
            lanes = p + bias - q
            keep = (lanes >> 8) & one
            return lanes & ((keep << 8) - keep)

        merged = positive_part(big_x, big_y) | positive_part(big_y, big_x)
        out.append(merged.to_bytes(2 * n, "big")[1::2])
    return b"".join(out)


def pixel_or(buffer):
    """OR the four channel bytes of each RGBA pixel: one byte per pixel."""
    n = len(buffer) // 4
    merged = 0
    for channel in range(4):
        merged |= int.from_bytes(buffer[channel::4], "big")
    return merged.to_bytes(n, "big")


def compare(old, new, threshold=16):
    """Compare two RGBA buffers of the same dimensions and return a Diff."""
    delta = abs_delta(old, new)
    nonzero = delta.translate(None, b"\x00")  # so that max() only walks the changed bytes
    table = bytes(
        SAME if level == 0 else STRONG if level >= threshold else TINY if level <= 2 else MEDIUM
        for level in range(256)
    )
    classes = pixel_or(delta.translate(table))
    return Diff(
        total_bytes=len(delta),
        bytes_changed=len(nonzero),
        total_pixels=len(classes),
        pixels_changed=len(classes) - classes.count(SAME),
        tiny=classes.count(TINY),
        medium=classes.count(MEDIUM),
        strong=classes.count(STRONG),
        max_delta=max(nonzero, default=0),
        classes=classes,
    )


# --- Sheets and PNG output --------------------------------------------------

GAP = 12
SEPARATOR_COLOR = (0x80, 0x80, 0x80)
SAME_COLOR = (0xF4, 0xF4, 0xF4)
SMALL_COLOR = (0xFF, 0x8C, 0x00)
STRONG_COLOR = (0xDC, 0x00, 0x00)


def build_sheet(width, height, old, new, classes):
    """Lay out before | after | difference map and return (width, height, rgba).

    In the map, unchanged pixels are light gray, changed pixels are orange,
    and pixels changed by the threshold or more are red.
    """
    colors = {SAME: SAME_COLOR, TINY: SMALL_COLOR, MEDIUM: SMALL_COLOR, STRONG: STRONG_COLOR}
    diff_map = bytearray(b"\xff" * (width * height * 4))
    for channel in range(3):
        table = bytes(colors.get(value, SAME_COLOR)[channel] for value in range(256))
        diff_map[channel::4] = classes.translate(table)
    separator = bytes(SEPARATOR_COLOR + (0xFF,)) * GAP
    stride = width * 4
    lines = []
    for y in range(height):
        row = slice(y * stride, (y + 1) * stride)
        lines.append(old[row] + separator + new[row] + separator + diff_map[row])
    return 3 * width + 2 * GAP, height, b"".join(lines)


def encode_png(width, height, rgba):
    """Encode a top-to-bottom RGBA pixel buffer as an 8-bit RGBA PNG."""

    def chunk(tag, payload):
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    stride = width * 4
    raw = b"".join(b"\x00" + rgba[y * stride:(y + 1) * stride] for y in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def write_png(path, width, height, rgba):
    """Write an 8-bit RGBA PNG from a top-to-bottom pixel buffer."""
    with open(path, "wb") as f:
        f.write(encode_png(width, height, rgba))
