"""Audit the declared workload, paired latency and independently recorded crossover."""
from collections import defaultdict
import csv
import json
from itertools import permutations
from math import ceil
from statistics import median

from ..stage72 import require
from ..stage100.orc.report import compare, ORDERS
from .cases import CASES, LENGTHS

FALLBACK = tuple(permutations(("old", "plain", "interpreter")))


def schedule(full):
    for number in range(1, 103 if full else 2):
        for index, name in enumerate(CASES):
            if name == "history" and number > 12:
                continue
            i = (number + index - 1) % 6
            modes = ORDERS[i]
            if name in ("ram", "cdc"):
                modes = FALLBACK[i]
            elif number % 2:
                modes = ("old", *modes)
            else:
                modes = (*modes, "old")
            for mode in modes:
                yield number, name, mode


def sequence(number, name):
    reuse = 9 if name == "history" else 1
    tail = ("block", "medium", "long", "fault", "repair") if number <= 12 else ()
    return ("source", "first", *("reuse",) * reuse, *tail)


def summary(values):
    mid = median(values)
    mad = median(abs(x-mid) for x in values)
    return dict(n=len(values), p50=mid, p95=sorted(values)[ceil(.95*len(values))-1], mad=mad)


def read_samples(out, full):
    measurements = {}
    with (out / "v1.csv").open() as f, (out / "kernel.csv").open() as k:
        v1, kernels = csv.DictReader(f), csv.DictReader(k)
        for w in range(1, 3 if full else 2):
            data = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
            for r, name, mode in schedule(full):
                identity = [str(w), name, str(r), mode]
                group = data[name][mode]
                peak = cold = 0
                for step in sequence(r, name):
                    row = next(v1)
                    require([row[t] for t in ("window", "case", "round", "mode", "step")]
                            == identity + [step], f"reordered V1: {row}")
                    wall, cpu, wait, launch, rss = [int(row[t]) for t in
                                                   ("wall", "cpu", "wait", "launch", "peak_kib")]
                    require(min(wall, cpu, rss) > 0 and rss >= peak and wait >= 0
                            and (launch > 0) == (step == "source"), f"invalid V1: {row}")
                    peak = rss
                    group[step].append(wall)
                    group[step + "_cpu"].append(cpu)
                    if step in ("source", "first"):
                        cold += wall + launch
                group["cold"].append(cold)
                group["peak_kib"].append(peak)
                if r <= 12 and mode != "old":
                    row = next(kernels)
                    require([row.pop(t) for t in ("window", "case", "round", "mode")] == identity,
                            f"reordered kernel: {row}")
                    require((int(row["prepare_ns"]) > 0) == (mode == "orc"), "packing")
                    for field, value in row.items():
                        require(int(value) >= 0, field)
                        group["kernel_" + field].append(int(value))
            measurements[w] = data
        require(next(v1, None) is None and next(kernels, None) is None, "extra samples")
    return measurements


def stats(group):
    metrics = {}
    for name, readings in group.items():
        metrics[name] = {key: summary(values) for key, values in readings.items()}
        metrics[name]["max_kib"] = max(readings["peak_kib"])
    results = dict(metrics=metrics)
    if "orc" in group:
        comparisons = {}
        for step in LENGTHS:
            trial = {}
            for mode in ("plain", "interpreter"):
                gains = {kind: compare(group[mode][step + suffix], group["orc"][step + suffix])
                         for kind, suffix in (("wall", ""), ("cpu", "_cpu"))}
                saving = metrics[mode][step]["p50"] - metrics["orc"][step]["p50"]
                extra = metrics["orc"]["cold"]["p50"] - metrics[mode]["cold"]["p50"]
                trial[mode] = dict(gains, estimated_reuses=max(0, ceil(extra / saving))
                                   if saving > 0 else None)
            clear = all(p[metric]["clear"] for p in trial.values() for metric in ("wall", "cpu"))
            comparisons[step] = dict(baselines=trial, clear=clear)
        results["orc"] = comparisons
    return results


def crossings(path, windows):
    """Observed sequence counts include all warm replies until stopping."""
    result = []
    with path.open() as f:
        rows = list(csv.DictReader(f))
    modes = ("plain", "interpreter", "orc")
    for w in windows:
        filtered = [row for row in rows if int(row["window"]) == w]
        groups = {m: [r for r in filtered if r["mode"] == m] for m in modes}
        n = len(groups["orc"]) - 2
        require(2 <= n <= 128 and sum(map(len, groups.values())) == len(filtered), "cumulative count")
        totals = {m: [] for m in modes}
        for mode, records in groups.items():
            require([(int(r["round"]), r["step"]) for r in records] ==
                    [(0, "source"), (0, "first")] + [(r, "long") for r in range(1, n+1)], "order")
            total = 0
            for row in records:
                require(row["case"] == "history" and int(row["wall"]) > 0, "invalid crossover")
                total += int(row["launch"]) + int(row["wall"])
                if row["step"] != "source":
                    totals[mode].append(total)
        first = {}
        for baseline in modes[:2]:
            first[baseline] = next((i for i in range(n+1)
                                    if totals["orc"][i] < totals[baseline][i]), None)
        lead = [totals["orc"][i] < min(totals[m][i] for m in modes[:2]) for i in range(n+1)]
        first_three = next((i for i in range(1, n-1) if all(lead[i:i+3])), None)
        require((first_three is None and n in (2, 128)) or first_three == n-2, "stop rule")
        result.append(dict(requests=n, first=first, three_from=first_three,
                           total_ns={k: v[-1] for k, v in totals.items()}))
    require(all(int(r["window"]) in windows for r in rows), "unexpected window")
    return result


def audit(out):
    run = json.loads((out / "run.json").read_text())
    full = run["command"] == "measure"
    require(run["command"] in ("measure", "check") and len(run["rejected"]) == 8 and
            all(r["actual"] == "interpreter" for r in run["rejected"].values()), "controls")
    groups = read_samples(out, full)
    windows = [{case: stats(group) for case, group in data.items()} for data in groups.values()]
    intervals = {}
    if full:
        for name in CASES:
            if "orc" not in windows[0][name]:
                continue
            intervals[name] = [[LENGTHS[a], LENGTHS[b]] for a, b in zip(LENGTHS, list(LENGTHS)[1:])
                               if all(w[name]["orc"][s]["clear"] for w in windows for s in (a, b))]
    return dict(windows=windows, intervals=intervals, cumulative=crossings(out/"cumulative.csv", groups))
