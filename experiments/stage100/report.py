"""Recheck the complete schedule and regenerate the stage 100 comparison table."""
from collections import defaultdict
import csv
import gzip
import json
from math import ceil
from pathlib import Path
from statistics import median
import sys

from ..stage72 import require
from .__main__ import CPUS, FIELDS, GROUPS, ROLES, schedule

STEPS = {
    "mac": ("check", "first", "reuse", "long", "error", "repair", "four", "map", "all"),
    "cdc": ("check", "first", "reuse", "long", "error", "repair", "four", "map", "all"),
    "pair": ("check", "first", "leaf", "undo", "width", "restore", "error", "repair",
             "four", "map", "all"),
}


def p95(seq):
    return sorted(seq)[ceil(.95 * len(seq))-1]


def read(path):
    metadata = json.loads((path / "run.json").read_bytes())
    rounds, cpus = metadata["rounds"], metadata["cpus"]
    require((rounds, cpus) in ((2, [10]), (102, list(CPUS))), "unexpected windows")
    rows = defaultdict(lambda: defaultdict(list))
    with gzip.open(path / "samples.csv.gz", "rt") as file:
        records = csv.DictReader(file)
        require(tuple(records.fieldnames) == FIELDS, "wrong fields")
        for window, cpu in enumerate(cpus, 1):
            block = metadata["windows"][str(window)]
            require(block["start"] < block["end"] and len(block["loads"]) == rounds, "missing samples")
            for n, group, case, role in schedule(rounds):
                hwm = 1
                for step in STEPS[case]:
                    record = next(records, {})
                    expected = (str(window), str(n), group, case, role, step)
                    require(tuple(record.get(k) for k in FIELDS[:6]) == expected, str(expected))
                    times = {k: int(record[k]) for k in FIELDS[6:]}
                    require(min(times.values()) >= 0 and times["peak_kib"] >= hwm
                            and times["wall"] == times["first"] + times["tail"] > 0,
                            str((record, expected)))
                    hwm = times["peak_kib"]
                    rows[group, case, step, cpu][role].append(times)
        require(next(records, None) is None, "unaccounted sample")
    return rows, metadata


def report(path):
    rows, meta = read(path)
    summary = []
    for group in GROUPS:
        for case, steps in STEPS.items():
            for step in steps:
                for cpu in meta["cpus"]:
                    record = dict(group=group, case=case, step=step, cpu=cpu)
                    values = rows[group, case, step, cpu]
                    for metric, field, fn in (("p50", "wall", median), ("p95", "wall", p95),
                                              ("proc", "cpu", median), ("first", "first", median),
                                              ("wait", "wait", p95), ("peak", "peak_kib", max)):
                        a, b, c = [fn([r[field] for r in values[role]]) for role in ROLES]
                        record.update({f"{metric}_{k}": x for k,x in zip(ROLES, (a,b,c), strict=True)})
                        if metric != "wait":
                            record[metric+"_pct"] = round((c / max(a,b) - 1) * 100, 2)
                        record[metric+"_delta"] = c - max(a,b)
                    record["risk"] = int(any(record[k+"_test"] > 1.05 * max(
                        record[k+"_base"], record[k+"_repeat"]) for k in ("p95", "peak")))
                    summary.append(record)
    return summary


if __name__ == "__main__":
    table = report(Path(sys.argv[1]))
    write = csv.DictWriter(sys.stdout, fieldnames=list(table[0]), lineterminator="\n")
    write.writeheader()
    write.writerows(table)
