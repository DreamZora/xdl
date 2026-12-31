"""Verify sample coverage and summarize only comparable mechanical operations."""
from collections import defaultdict
import csv
from math import ceil
from pathlib import Path
from statistics import median
import sys

from .__main__ import COLD, LANGS, WARM


def latency(group, field):
    samples = sorted(int(row[field]) / 1000 for row in group.values())
    if len(samples) == 1:
        return f"{samples[0]:8.3f} ms"
    p95 = samples[ceil(len(samples) * .95) - 1]
    return f"median {median(samples):8.3f} ms  P95 {p95:8.3f} ms"


def read(path):
    rows = defaultdict(dict)
    with Path(path).open() as stream:
        reader = csv.DictReader(stream)
        resident = "rebuilt" in reader.fieldnames
        for row in reader:
            key = row["phase"], row["key"], row["lang"]
            index = int(row["round"])
            if index in rows[key]:
                raise ValueError(f"duplicate {key} {index}")
            if row["phase"] != "bad":
                expected = sum(int(row[field]) for field in ("generate_us", "compile_us", "run_us"))
                if not 0 <= int(row["checked_us"]) - expected <= 2:
                    raise ValueError("invalid time decomposition")
            rows[key][index] = row
    langs = WARM if resident else LANGS
    if any(key[2] == "xdl" for key in rows):
        # Preserve the original labels when reviewing archived measurements.
        langs = tuple(name.replace("xumi", "xdl") for name in langs)
    expected = {} if resident else {(phase, "mac1"): 7 for phase in COLD}
    expected.update({("first", "mac1"): 1, ("params", "mac0"): 101, ("params", "mac1"): 101})
    if len(rows) != len(expected)*len(langs):
        raise ValueError("missing language, task or extra sample group")
    for (phase, key), n in expected.items():
        for lang in langs:
            group = rows[phase, key, lang]
            if set(group) != set(range(n)):
                raise ValueError(f"{phase} {key} {lang}: missing round or extra sample")
            field = "generate_us" if phase == "bad" else "checked_us"
            peak = max(int(row["generation_peak_kib"]) for row in group.values())
            extra = ""
            if resident:
                extra = f"  SV {latency(group, 'generate_us')}"
                if lang in ("xumi-v1", "xdl-v1"):
                    rebuilt = sum(row["rebuilt"] == "Trial" for row in group.values())
                    reused = sum(row["reused"] == "Trial" for row in group.values())
                    extra += f"  rebuilt {rebuilt}  reused {reused}"
            print(f"{phase:7s} {key} {lang:6s} {n:3d}   {latency(group, field)}  peak {peak} KiB{extra}")


if __name__ == "__main__":
    read(sys.argv[1])
