"""Recompute nearest-rank statistics from complete storage_cost CSV pairs."""

import csv
from pathlib import Path
import statistics
import sys


def summarize(path):
    with path.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.reader(stream))
    columns = ["round", "first", "image_untracked_ns", "bare_tracked_ns"]
    if len(rows) != 102 or rows[0] != columns:
        raise ValueError(f"{path}: expected header and 101 pairs")
    image, bare = [], []
    for i, (index, first, a, b) in enumerate(rows[1:], 1):
        order = "image" if i % 2 else "bare"
        if index != str(i) or first != order or min(int(a), int(b)) <= 0:
            raise ValueError(f"{path}: invalid pair {i}")
        image.append(int(a))
        bare.append(int(b))

    def report(label, ns):
        times = sorted(ns)
        print(f"{label} P50={times[50] / 1e6:.3f} P95={times[95] / 1e6:.3f} ms")

    print(path)
    report("image", image)
    report("bare", bare)
    report("bare - image", [b - a for a, b in zip(image, bare)])
    increase = statistics.median((b - a) / a for a, b in zip(image, bare))
    mid = statistics.median(image)
    mad = statistics.median(abs(t - mid) for t in image)
    print(f"paired median change={increase:.2%} image 3*MAD/P50={3 * mad / mid:.1%}")


if __name__ == "__main__":
    root = Path(__file__).parent
    archives = ("paired.csv", "repeat.csv", "final-a.csv", "final-b.csv")
    for path in list(map(Path, sys.argv[1:])) or [root / name for name in archives]:
        summarize(path)
