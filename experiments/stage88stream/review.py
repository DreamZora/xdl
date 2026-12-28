"""Recompute the six peak limits and both delivery controls without running xdl."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

from ..stage74 import digest
from ..stage74.report import require
from ..stage79a import PHASES
from ..stage82delivery import read
from ..stage83edge.__main__ import review as check_edges
from ..stage83perf import EXTRA, reference
from ..stage88map import HERE as PREVIOUS
from ..stage88map.limits import MODES, ORDERS, TOPS
from . import HERE, PROGRAMS, SOURCES


def controls(data):
    require(data["programs"] == PROGRAMS and data["sources"] == SOURCES
            and data["patch"] == digest(HERE / "stream.patch")
            and data["rust"].startswith("rustc 1.99.0 "), "build identity")
    require(data["edges"]["programs"] == list(PROGRAMS.values()), "edge binaries")
    check_edges(data["edges"])
    require(data["mutations"] == read(PREVIOUS / "results/peak.json")["mutations"], "Pair")
    # Freeze each RAM artifact, active receipt, coordinates, altered input
    # and exact diagnostic with both source-comment modes.
    fingerprint = sha256(json.dumps(data["ram"], sort_keys=True).encode()).hexdigest()
    require(fingerprint == "534d717574f0f26d7e9a5d53571463a064cd22734aa40a9f878222ff60a9bbe5",
            "RAM controls")
    require(data["workload"] == reference(), "delivery reference")


def boundary(cases, risks):
    require(cases.keys() == TOPS.keys(), "missing boundary input")
    old = read(PREVIOUS / "repeat/limits.json.gz")["cases"]
    result = {}
    for name, case in cases.items():
        original = old[name]
        for key in ("inputs", "files", "coverage", "results"):
            require(case[key] == original[key], (name, key))
        series = case["samples"]
        require([(r["mode"], r["role"]) for r in series]
                == [(m, k) for order in ORDERS for m in MODES for k in order], "sample order")
        require(all(type(r[k]) is int and r[k] > 0 for r in series
                    for k in ("wall_ns", "cpu_ns", "peak_kib")), "sample metrics")
        result[name] = {}
        for mode in MODES:
            groups = [[r for r in series if r["mode"] == mode and r["role"] == role]
                      for role in PROGRAMS]
            a, b = [max(r["peak_kib"] for r in rows) for rows in groups]
            result[name][mode] = dict(
                peak_kib=[a, b], reduction_pct=round(100 * (a - b) / a, 2),
                wall_ms=[median(r["wall_ns"] for r in rows) / 1e6 for rows in groups],
                cpu_ms=[median(r["cpu_ns"] for r in rows) / 1e6 for rows in groups],
            )
            if b * 5 > a * 4:
                risks.append([name, mode, "less than 20% reduction"])
    return result


def delivery(cases, risks):
    require(cases.keys() == PHASES.keys(), "delivery coverage")
    for name, by_role in cases.items():
        require(by_role.keys() == PROGRAMS.keys(), "delivery binaries")
        phases = (*PHASES[name], "verify", *EXTRA)
        for row in by_role.values():
            require(set(row) == set(phases) and all(type(v) is int and v > 0 for v in row.values()),
                    "delivery peaks")
        for phase in phases:
            if by_role["B"][phase] * 10 > by_role["A"][phase] * 11:
                risks.append([name, phase, "over 110%"])


def monitoring(data):
    samples = data["monitor_samples"]
    core = data["core"]
    require(data["cpu"] == core[0] and len(data["monitor"]) == 1
            and data["monitor"][0] not in core and len(samples) > 1, "monitor")
    sibling = []
    for i, row in enumerate(samples):
        require(not row["unreadable"] and (i == 0 or row["seconds"] > samples[i - 1]["seconds"]),
                "incomplete survey")
        if i and (i % 5 == 0 or i == len(samples) - 1):
            require(set(row["siblings"]) == set(map(str, core[1:])), "sibling")
            for ticks in row["siblings"].values():
                require(0 <= ticks["idle"] <= ticks["total"] and ticks["total"] > 0, "ticks")
                sibling.append(100 * (1 - ticks["idle"] / ticks["total"]))
    duration = sum(r["wall_ns"] for case in data["cases"].values() for r in case["samples"])
    require(samples[-1]["seconds"] * 1e9 >= duration, "truncated survey")
    return dict(samples=len(samples), peak_load=max(s["load1"] for s in samples),
                busy_samples=sum(bool(s["processes"]) for s in samples),
                tools=sorted({p for s in samples for p in s["processes"]}),
                max_sibling_pct=max(sibling, default=None))


def assess(data):
    controls(data)
    risks = []
    costs = boundary(data["cases"], risks)
    delivery(data["delivery"], risks)
    return dict(boundary=costs, delivery=data["delivery"], monitor=monitoring(data), risks=risks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, nargs="?", default=HERE / "results.json.gz")
    print(json.dumps(assess(read(parser.parse_args().path)), indent=2))
