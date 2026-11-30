#!/usr/bin/env python3
"""Measure how many bytes of pixel data differ between two images.

Examples:
    python3 snapcmp.py before.png after.png
    python3 snapcmp.py before.png after.png --sheet diff.png
    python3 snapcmp.py expected.png actual.png --max-strong 0.1 -q

Both images are decoded to 8-bit RGBA, then compared byte by byte, so the
result does not depend on how the files are compressed or on their metadata.

Exit status: 0 if the pixels are identical (or within the --max-* limits),
1 if they differ, 2 on error. See README.md.
"""
import argparse
import os
import sys

from snaplib import (
    ImageError, add_common_arguments, add_limit_arguments, build_sheet, compare, delta_labels, over_limit,
    percent, pick_decoder, run_cli, write_png,
)


def read_file(path):
    with open(path, "rb") as f:
        return f.read()


def run(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("before", help="the old image")
    parser.add_argument("after", help="the new image")
    parser.add_argument("--sheet", metavar="OUT.png", help="write a before | after | difference map image")
    parser.add_argument("-q", "--quiet", action="store_true", help="print nothing, only set the exit status")
    add_limit_arguments(parser)
    add_common_arguments(parser)
    args = parser.parse_args(argv)

    def say(*lines):
        if not args.quiet:
            print("\n".join(lines))

    title = f"{args.before} vs {args.after}"
    old_data = read_file(args.before)
    new_data = read_file(args.after)

    label, decode_any = pick_decoder(args.decoder)

    def decode(path, data):
        try:
            return decode_any(data)
        except ImageError as error:
            raise ImageError(f"{path}: {error}") from None

    # Decode even when the files are byte-identical, so that a file that is
    # not an image is reported as an error rather than as "identical".
    old_w, old_h, old = decode(args.before, old_data)
    if old_data == new_data:
        say(f"{title}: identical files, {old_w}x{old_h}")
        return 0
    new_w, new_h, new = decode(args.after, new_data)
    if (old_w, old_h) != (new_w, new_h):
        say(f"{title}: size differs, {old_w}x{old_h} vs {new_w}x{new_h}")
        return 1

    diff = compare(old, new, args.threshold)
    if not diff.bytes_changed:
        say(f"{title}: identical pixels, {old_w}x{old_h} (the files differ: encoding or metadata)")
        return 0

    tiny, medium, strong = delta_labels(args.threshold)
    lines = [
        f"{title}: {old_w}x{old_h}, decoder {label}",
        f"bytes differing:   {diff.bytes_changed} / {diff.total_bytes}  ({percent(diff.bytes_changed, diff.total_bytes)})",
        f"pixels differing:  {diff.pixels_changed} / {diff.total_pixels}  ({percent(diff.pixels_changed, diff.total_pixels)})",
    ]
    if tiny:
        lines.append(f"  {'delta ' + tiny + ':':<16} {diff.tiny}")
    if medium:
        lines.append(f"  {'delta ' + medium + ':':<16} {diff.medium}")
    lines.append(f"  {'delta ' + strong + ':':<16} {diff.strong}  ({percent(diff.strong, diff.total_pixels)})")
    lines.append(f"max channel delta: {diff.max_delta}")

    if args.sheet:
        folder = os.path.dirname(args.sheet)
        if folder:
            os.makedirs(folder, exist_ok=True)
        write_png(args.sheet, *build_sheet(old_w, old_h, old, new, diff.classes))
        lines.append(f"sheet:             {args.sheet}")
    say(*lines)

    if args.max_changed is None and args.max_strong is None:
        return 1
    return 1 if over_limit(args, diff) else 0


def main(argv=None):
    return run_cli("snapcmp", run, argv)


if __name__ == "__main__":
    sys.exit(main())
