#!/usr/bin/env python3
"""Measure how much each image changed between two versions of a git repository.

Examples:
    # last commit against the one before it
    python3 snapdiff.py ~/code/my-repo --base HEAD~1 --head HEAD

    # uncommitted changes against the last commit
    python3 snapdiff.py ~/code/my-repo --base HEAD

    # fail a CI job when an image changed visibly
    python3 snapdiff.py . --base origin/main --head HEAD --max-strong 0.1

Writes one line per image to a TSV report and prints a summary.

Exit status: 0 on success, 1 if an image exceeds a --max-* limit, 2 on error
or if an image could not be read. See README.md.
"""
import argparse
import csv
import sys

from snaplib import (
    ImageError, add_common_arguments, add_limit_arguments, changed_images, check_ref, compare,
    over_limit, pick_decoder, read_version, repo_root, run_cli,
)

FIELDS = [
    "path", "status", "size_before", "size_after", "bytes_changed", "pixels_changed",
    "pixels_changed_pct", "pixels_strong_pct", "max_delta", "note",
]
BUCKETS = [(0.5, "< 0.5 %"), (2, "0.5 - 2 %"), (5, "2 - 5 %"), (15, "5 - 15 %"), (float("inf"), ">= 15 %")]


def measure(root, args, decode, path):
    """Compare both versions of one modified image; return (report fields, over the limit?)."""
    try:
        old_w, old_h, old = decode(read_version(root, args.base, path))
        new_w, new_h, new = decode(read_version(root, args.head, path))
    except ImageError as error:
        return {"status": "ERROR", "note": str(error)}, False
    row = {"size_before": f"{old_w}x{old_h}", "size_after": f"{new_w}x{new_h}"}
    if (old_w, old_h) != (new_w, new_h):
        row["status"] = "SIZE"
        return row, True
    diff = compare(old, new, args.threshold)
    row.update(
        status="CHANGED" if diff.bytes_changed else "SAME",
        bytes_changed=diff.bytes_changed,
        pixels_changed=diff.pixels_changed,
        pixels_changed_pct=f"{100 * diff.pixels_changed / diff.total_pixels:.3f}",
        pixels_strong_pct=f"{100 * diff.strong / diff.total_pixels:.3f}",
        max_delta=diff.max_delta,
    )
    return row, over_limit(args, diff)


def run(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("repo", help="path to the git repository, or to a folder inside it")
    parser.add_argument("--base", required=True, help="git ref holding the old images, e.g. HEAD~1 or origin/main")
    parser.add_argument("--head", help="git ref holding the new images; omit to use the working tree")
    parser.add_argument("--pattern", default="*.png", help="git pathspec selecting the images (default: *.png)")
    parser.add_argument("--out", default="snapdiff.tsv", help="report file to write (default: snapdiff.tsv)")
    add_limit_arguments(parser)
    add_common_arguments(parser)
    args = parser.parse_args(argv)

    root = repo_root(args.repo)
    check_ref(root, args.base)
    if args.head:
        check_ref(root, args.head)
    label, decode = pick_decoder(args.decoder)
    changes = changed_images(args.repo, args.base, args.head, args.pattern)

    rows = []
    over = 0
    show_progress = sys.stderr.isatty()
    # The report is opened before the batch, so a bad --out fails at once.
    with open(args.out, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, FIELDS, delimiter="\t", lineterminator="\n", restval="")
        writer.writeheader()
        for index, (status, path) in enumerate(changes, 1):
            if show_progress:
                print(f"\r{index}/{len(changes)}", end="", file=sys.stderr)
            if status == "M":
                row, exceeded = measure(root, args, decode, path)
                over += exceeded
            elif status in ("A", "D"):
                row = {"status": "ADDED" if status == "A" else "DELETED"}
            else:
                row = {"status": "ERROR", "note": f"unsupported git status: {status}"}
            row["path"] = path
            writer.writerow(row)
            rows.append(row)
    if show_progress and changes:
        print(file=sys.stderr)

    if not rows:
        print(f"No image differs between the two versions -> {args.out}")
        return 0

    def count(status):
        return sum(1 for row in rows if row["status"] == status)

    measured = [float(row["pixels_changed_pct"]) for row in rows if row["status"] == "CHANGED"]
    listed = "1 image" if len(rows) == 1 else f"{len(rows)} images"
    print(f"{listed} listed, {len(measured)} changed (decoder {label}, threshold {args.threshold}) -> {args.out}")
    for status in ("SAME", "SIZE", "ADDED", "DELETED", "ERROR"):
        if count(status):
            print(f"  {status.lower()}: {count(status)}")
    if measured:
        print("Share of pixels that changed, per changed image:")
        low = 0.0
        for high, bucket in BUCKETS:
            in_bucket = sum(1 for value in measured if low <= value < high)
            if in_bucket:
                print(f"  {bucket:>10}: {in_bucket}")
            low = high

    for row in rows:
        if row["status"] == "ERROR":
            print(f"snapdiff: {row['path']}: {row['note']}", file=sys.stderr)
    if count("ERROR"):
        return 2
    if args.max_changed is not None or args.max_strong is not None:
        print(f"Images over the limit: {over}" if over else "All images within the limit")
        return 1 if over else 0
    return 0


def main(argv=None):
    return run_cli("snapdiff", run, argv)


if __name__ == "__main__":
    sys.exit(main())
