"""Paired ORC versus each interpreter. Each length, window and design is independent."""
from collections import defaultdict
import csv
import json
from itertools import permutations
from math import ceil
from statistics import median

from ...stage72 import require
from . import CASES, HITS, SHORT, STEPS


ORDERS = tuple(permutations(("plain", "interpreter", "orc")))


def schedule(kind):
    windows, rounds, full = {"check": (1, 1, 1), "pilot": (1, 6, 6), "measure": (2, 102, 12)}[kind]
    for w in range(1, windows + 1):
        for r in range(1, rounds + 1):
            for i, case in enumerate(CASES):
                for mode in ORDERS[(r-1+i) % len(ORDERS)]:
                    yield w, r, case, mode, r <= full


def read(out, kind):
    groups = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    with (out / "samples.csv").open() as f:
        rows = csv.DictReader(f)
        for w, r, name, mode, full in schedule(kind):
            peak = 1
            for step in STEPS if full else SHORT:
                row = next(rows, {})
                require((row.get("window"), row.get("round"), row.get("case"),
                         row.get("mode"), row.get("step")) == (str(w), str(r), name, mode, step),
                        f"missing or reordered row: {row}")
                fields = {k: int(row[k]) for k in ("wall", "cpu", "wait", "first", "tail", "peak_kib")}
                require(min(fields.values()) >= 0 and fields["peak_kib"] >= peak
                        and fields["wall"] == fields["first"] + fields["tail"] > 0, "invalid sample")
                peak = fields["peak_kib"]
                groups[w, name][mode][step].append(fields)
        require(next(rows, None) is None, "untracked sample")
    return groups


def compare(base, jit):
    mid = median(base)
    band = 3 * median(abs(v - mid) for v in base) / mid
    gain = 1 - median(j / b for j, b in zip(jit, base, strict=True))
    return dict(band=band, gain=gain, clear=gain > band)


def summary(group):
    def values(mode, key, metric):
        return [row[metric] for row in group[mode][key]]

    stats = {}
    for step in STEPS:
        samples = {}
        for mode in group:
            wall = values(mode, step, "wall")
            samples[mode] = dict(n=len(wall), wall_p50_ns=median(wall),
                                 wall_p95_ns=sorted(wall)[ceil(.95 * len(wall))-1],
                                 cpu_p50_ns=median(values(mode, step, "cpu")),
                                 peak_kib=max(values(mode, step, "peak_kib")))
        stats[step] = samples

    first = {mode: median(a + b for a, b in zip(values(mode, "source", "wall"),
                                                values(mode, "first", "wall"), strict=True))
             for mode in group}
    crossings = {}
    for step in HITS:
        trials = {}
        for mode in ("plain", "interpreter"):
            test = {metric: compare(values(mode, step, metric), values("orc", step, metric))
                    for metric in ("wall", "cpu")}
            gain = stats[step][mode]["wall_p50_ns"] - stats[step]["orc"]["wall_p50_ns"]
            test["estimated_reuses"] = (max(0, ceil((first["orc"] - first[mode])/gain))
                                        if gain > 0 else None)
            trials[mode] = test
        crossings[step] = dict(pairs=trials,
                               clear=all(t[m]["clear"] for t in trials.values() for m in ("wall", "cpu")))
    return dict(cold_ns=first, operations=stats, reuse=crossings)


def report(out):
    kind = json.loads((out / "run.json").read_text())["kind"]
    groups = read(out, kind)
    results = {name: [summary(group) for (w, n), group in groups.items() if n == name]
               for name in CASES}
    intervals = {}
    if kind == "measure":
        for case, windows in results.items():
            intervals[case] = [[HITS[a], HITS[b]] for a, b in zip(HITS, list(HITS)[1:])
                               if all(w["reuse"][k]["clear"] for w in windows for k in (a, b))]
    return dict(kind=kind, results=results, measured_intervals=intervals)
