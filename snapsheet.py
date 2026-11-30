#!/usr/bin/env python3
"""Build before | after | difference sheets for the images that changed the most.

Examples:
    python3 snapsheet.py ~/code/my-repo snapdiff.tsv --base HEAD~1 --head HEAD --min 5
    python3 snapsheet.py ~/code/my-repo snapdiff.tsv --base HEAD --top 10

Each sheet shows the old image, the new image, and a map of the pixels that
differ: orange for a small difference, red for a difference of `--threshold`
levels or more. Run snapdiff.py first to get the report, and pass the same
--base and --head here.

Exit status: 0 on success, 2 on error or if an image was skipped. See README.md.
"""
import argparse
import csv
import os
import re
import sys

from snaplib import (
    ImageError, ToolError, add_common_arguments, build_sheet, check_ref, compare, count_arg,
    delta_labels, percent_arg, pick_decoder, read_version, repo_root, run_cli, write_png,
)

REQUIRED = ("path", "status", "pixels_changed_pct")


def load_report(path):
    """Return [(pixels_changed_pct, image path)] for the changed images of a snapdiff report."""
    selected = []
    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        missing = [name for name in REQUIRED if name not in (reader.fieldnames or [])]
        if missing:
            raise ToolError(f"{path} is not a snapdiff report: missing column {missing[0]}")
        try:
            for row in reader:
                if row["status"] == "CHANGED":
                    selected.append((float(row["pixels_changed_pct"]), row["path"]))
        except (csv.Error, TypeError, ValueError):
            raise ToolError(f"{path}, line {reader.line_num}: malformed report line") from None
    return selected


def run(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("repo", help="path to the git repository, or to a folder inside it")
    parser.add_argument("report", help="TSV report written by snapdiff.py")
    parser.add_argument("--base", required=True, help="git ref holding the old images (same as for snapdiff.py)")
    parser.add_argument("--head", help="git ref holding the new images; omit to use the working tree")
    parser.add_argument("--min", type=percent_arg, default=0, metavar="PCT",
                        help="only images with at least PCT %% of changed pixels")
    parser.add_argument("--top", type=count_arg, metavar="N", help="only the N most changed images")
    parser.add_argument("--out", default="sheets", help="folder to write the sheets to (default: sheets)")
    add_common_arguments(parser)
    args = parser.parse_args(argv)

    selected = [item for item in load_report(args.report) if item[0] >= args.min]
    selected.sort(key=lambda item: (-item[0], item[1]))
    selected = selected[:args.top]
    if not selected:
        print("No image matches the selection.")
        return 0

    root = repo_root(args.repo)
    check_ref(root, args.base)
    if args.head:
        check_ref(root, args.head)
    _label, decode = pick_decoder(args.decoder)
    os.makedirs(args.out, exist_ok=True)

    tiny, medium, strong = delta_labels(args.threshold)
    print(f"{'changed':>8}  {tiny or '-':>7}  {medium or '-':>7}  {strong:>7}  max  sheet")
    skipped = 0
    for index, (_reported, path) in enumerate(selected, 1):
        try:
            old_w, old_h, old = decode(read_version(root, args.base, path))
            new_w, new_h, new = decode(read_version(root, args.head, path))
            if (old_w, old_h) != (new_w, new_h):
                raise ImageError(f"size differs, {old_w}x{old_h} vs {new_w}x{new_h}; is the report from the same refs?")
        except ImageError as error:
            print(f"snapsheet: {path}: skipped: {error}", file=sys.stderr)
            skipped += 1
            continue
        diff = compare(old, new, args.threshold)
        base_name = os.path.splitext(os.path.basename(path))[0]
        name = re.sub(r"[^A-Za-z0-9]+", "-", base_name).strip("-")[-120:].lstrip("-") or "image"
        sheet = os.path.join(args.out, f"{index:02d}-{name}.png")
        write_png(sheet, *build_sheet(old_w, old_h, old, new, diff.classes))

        changed = max(diff.pixels_changed, 1)
        shares = "  ".join(f"{100 * part / changed:6.1f}%" for part in (diff.tiny, diff.medium, diff.strong))
        print(f"{100 * diff.pixels_changed / diff.total_pixels:7.2f}%  {shares}  {diff.max_delta:3d}  {sheet}")
    return 2 if skipped else 0


def main(argv=None):
    return run_cli("snapsheet", run, argv)


if __name__ == "__main__":
    sys.exit(main())
