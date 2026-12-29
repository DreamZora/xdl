"""Summarize a complete window of 102 edit and 12 delivery rounds per task."""
from math import ceil
import json
from pathlib import Path
from statistics import median
import sys

from ...stage78lang import require
from .measure import ACTIONS, ORDERS


def summary(data):
    for group, count in (("editing", 102), ("delivery", 12)):
        for job in ("narrow", "wide"):
            for method in ("derived", "function"):
                samples = data[group][job][method]
                for op in ACTIONS if group == "editing" else ("first",):
                    row = {}
                    for name in ORDERS[0]:
                        seq = samples[name][op]
                        peak = samples[name]["peak_kib"]
                        require(len(seq) == count == len(peak), (job, method, op))
                        tail = sorted(seq)[ceil(count * 0.95) - 1]
                        row[name] = dict(p50=median(p[0] for p in seq), p95=tail[0], cpu=tail[1],
                                         wait=tail[2], peak=max(peak))
                    old = max(row[name]["p95"] for name in ("original", "repeat"))
                    delta = row["migration"]["p95"] - old
                    yield dict(group=group, job=job, method=method, operation=op, **row,
                               baseline=old, delta=delta, delta_pct=100 * delta / old,
                               risk=delta * 20 > old)


if __name__ == "__main__":
    result = {}
    for name in sys.argv[1:]:
        data = json.loads(Path(name).read_text())
        require(data["cpu"] not in result, "duplicate CPU")
        result[data["cpu"]] = list(summary(data))
    print(json.dumps(result, indent=2))
