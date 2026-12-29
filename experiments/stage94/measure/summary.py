"""Verify sample coverage and summarize only comparable mechanical operations."""
from collections import defaultdict
import csv
from math import ceil
from pathlib import Path
from statistics import median
import sys

from .__main__ import COLD, LANGS


def read(path):
    rows = defaultdict(dict)
    with Path(path).open() as stream:
        for row in csv.DictReader(stream):
            key = row["phase"], row["key"], row["lang"]
            index = int(row["round"])
            if index in rows[key]:
                raise ValueError(f"duplicate {key} {index}")
            if row["phase"] != "bad":
                expected = sum(int(row[field]) for field in ("generate_us", "compile_us", "run_us"))
                if not 0 <= int(row["checked_us"]) - expected <= 2:
                    raise ValueError("invalid time decomposition")
            rows[key][index] = row
    expected = {(phase, "mac1"): 7 for phase in COLD}
    expected.update({("first", "mac1"): 1, ("params", "mac0"): 101, ("params", "mac1"): 101})
    if len(rows) != len(expected)*len(LANGS):
        raise ValueError("missing language, task or extra sample group")
    for (phase, key), n in expected.items():
        for lang in LANGS:
            group = rows[phase, key, lang]
            if set(group) != set(range(n)):
                raise ValueError(f"{phase} {key} {lang}: missing round or extra sample")
            field = "generate_us" if phase == "bad" else "checked_us"
            samples = sorted(int(row[field]) / 1000 for row in group.values())
            p95 = samples[ceil(n*.95)-1]
            peak = max(int(row["generation_peak_kib"]) for row in group.values())
            print(f"{phase:7s} {key} {lang:6s} {n:3d}   median {median(samples):8.3f} ms  "
                  f"P95 {p95:8.3f} ms  peak {peak} KiB")


if __name__ == "__main__":
    read(sys.argv[1])
