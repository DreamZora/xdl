"""Balanced static CLI comparisons on Linux."""
from itertools import permutations
from math import exp, log, sqrt
from statistics import median

from ..stage74.report import require
from ..stage78perf import choose

PHASES = {"r6c": ("sv", "v", "rtlil", "gates", "netmap"),
          "n4b": ("sv", "v", "map")}
ORDERS = ["".join(p) for p in permutations("ABR")] * 2


def issues(window):
    choice = choose(window["preflight"])
    if choice["reasons"]:
        require("runs" not in window, "measurements after failed preflight")
        return choice["reasons"]
    require(choice["cpu"] == window["cpu"], "changed core")
    problems = set()
    observations = window["samples"]
    require(len(observations) >= 2, "no load samples")
    for i, row in enumerate(observations):
        if row["unreadable"] or row["processes"]:
            problems.add("concurrent-tools-or-unreadable")
        if row["load1"] >= len(window["preflight"]["available"])/4:
            problems.add("host-load")
        if i and not 0 < row["seconds"] - observations[i-1]["seconds"] < 1.5:
            problems.add("sampling-gap")
        if (i and i % 5 == 0) or i == len(observations)-1:
            require(set(row.get("siblings", {})) == set(map(str, choice["best_group"][1:])),
                    "missing sibling measurements")
        if "siblings" in row:
            for v in row["siblings"].values():
                if not 0 <= v["idle"] <= v["total"] or 10*v["idle"] <= 9*v["total"]:
                    problems.add("core-occupancy")
    if window["policy"] != window["end_policy"]:
        problems.add("policy")
    return sorted(problems)


def statistics(times):
    require(len(times) == 12, "need two complete permutations")
    ratios = [b / sqrt(a*r) for a, b, r in times]
    noise = exp(median(abs(log(a/r)) for a, _, r in times))
    threshold = max(1.05, noise)
    higher = sum(b > max(a, r) for a, b, r in times)
    lower = sum(b < min(a, r) for a, b, r in times)
    refs = [median(t[1]/t[i] for t in times) for i in (0, 2)]
    mid = median(ratios)
    summary = {k: [median(values), max(values)]
               for k, values in zip("ABR", zip(*times, strict=True), strict=True)}
    decision = "uncertain"
    if noise <= 1.10:
        if mid > threshold and higher >= 10 and min(refs) > 1:
            decision = "slower"
        if mid < 1/threshold and lower >= 10 and max(refs) < 1:
            decision = "faster"
    return dict(p50_p95=summary, ratio=mid, references=refs, noise=noise, higher=higher,
                lower=lower, direction=decision)


def summarize(window):
    excluded = issues(window)
    if "runs" not in window:
        require(excluded, "missing measurements")
        return {}
    require(window["runs"].keys() == PHASES.keys(), "missing workload")
    result = {}
    for name, formats in PHASES.items():
        runs = window["runs"][name]
        require([r["order"] for r in runs] == ORDERS, "unbalanced order")
        phases = (*formats, "verify")
        values = {}
        for row in runs:
            require(set(row["values"]) == set("ABR"), "missing build")
            for label, data in row["values"].items():
                require(set(data) == set(phases), "missing phase")
                for k, s in data.items():
                    require(s["cpu"] == window["cpu"] and min(s["wall"], s["cpu_ns"], s["rss"]) > 0
                            and 0 <= s["wait"] <= s["wall"], k)
                items = {k: v["wall"] for k, v in data.items()}
                items.update(total=sum(items.values()), cpu_ns=sum(v["cpu_ns"] for v in data.values()),
                             rss=max(v["rss"] for v in data.values()))
                for key, value in items.items():
                    values.setdefault(key, {}).setdefault(label, []).append(value)
        result[name] = {k: statistics(list(zip(*(series[l] for l in "ABR"), strict=True)))
                        for k, series in values.items()}
        if excluded:
            for item in result[name].values():
                item["direction"] = "uncertain"
    return result
