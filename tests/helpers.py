"""Fixtures and helpers shared by the tests. No image file is stored in the repository."""
import contextlib
import importlib.util
import io
import os
import random
import shutil
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import snaplib  # noqa: E402


def random_rgba(width, height, seed=0):
    """A reproducible RGBA buffer that uses every kind of alpha value."""
    rng = random.Random(seed)
    return bytes(rng.getrandbits(8) for _ in range(width * height * 4))


def opaque(rgba):
    """The same pixels with alpha forced to 255."""
    out = bytearray(rgba)
    out[3::4] = b"\xff" * (len(rgba) // 4)
    return bytes(out)


def chunk(tag, payload):
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)


def make_png(width, height, color_type, depth, rows, extra=b"", level=9):
    """Encode any PNG flavour from raw scanlines (filter 0). `extra` goes before IDAT."""
    raw = b"".join(b"\x00" + row for row in rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth, color_type, 0, 0, 0))
        + extra
        + chunk(b"IDAT", zlib.compress(raw, level))
        + chunk(b"IEND", b"")
    )


def reencode(width, height, rgba):
    """The same pixels as `snaplib.encode_png`, in a file with different bytes."""
    stride = width * 4
    rows = [rgba[y * stride:(y + 1) * stride] for y in range(height)]
    return make_png(width, height, 6, 8, rows, extra=chunk(b"tEXt", b"Comment\x00re-encoded"), level=1)


def available_decoders():
    """{label: decode} for every decoder usable on this machine."""
    found = {}
    if importlib.util.find_spec("PIL") is not None:
        found["pillow"] = snaplib.pick_decoder("pillow")[1]
    if shutil.which("sips"):
        found["sips"] = snaplib.pick_decoder("sips")[1]
    return found


def run_main(main, *argv):
    """Call a command's main() in process and return (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = main([str(arg) for arg in argv])
        except SystemExit as stop:  # argparse exits by itself on bad options
            code = stop.code
    return code, out.getvalue(), err.getvalue()
