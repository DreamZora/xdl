"""Validate identities, all raw commands, exact controls and the preregistered thresholds."""
import argparse
from hashlib import sha256
import json
from math import exp, log, sqrt
from pathlib import Path
from statistics import median

from ..stage74 import digest
from ..stage74.report import require
from ..stage79a import ORDERS
from ..stage82delivery import read
from ..stage83edge.__main__ import review as review_edges
from ..stage83perf import RSS_ORDERS
from ..stage83perf.report import environment
from ..stage88map import SYSTEMS
from ..stage88stream import HERE as PREVIOUS, SOURCES
from . import EXTRA, HERE, OUTPUTS, REV, STATIC, TRIAL, groups
from .build import BUILD, PATCH
from .prepare import save as write

KEYS = {f"{name}/{mapping}": mapping for name in SYSTEMS for mapping in OUTPUTS}
METRICS = ("wall", "cpu_ns")


def validate(data):
    stamp = data["build"]
    require(stamp["commit"] == REV and stamp["programs"] == dict(A=STATIC, B=TRIAL)
            and stamp["command"] == BUILD and stamp["patch"] == digest(PATCH)
            and stamp["flags"] == "-C target-feature=+crt-static --remap-path-prefix={root}=."
            and stamp["sources"] == SOURCES and stamp["rust"].startswith("rustc 1.99.0 "),
            "wrong build")
    require(data["edges"]["programs"] == [STATIC, TRIAL], "wrong control binaries")
    review_edges(data["edges"])
    old = read(PREVIOUS / "results.json.gz")
    require(data["pair"] == old["mutations"] and data["ram"] == old["ram"], "RAM or Pair")
    require(data["systems"].keys() == SYSTEMS.keys(), "missing system")
    for name, case in data["systems"].items():
        for mapping, outputs in OUTPUTS.items():
            replies = case["replies"][mapping]
            expected = dict(ok=True, top=SYSTEMS[name], verified=["map", *sorted(outputs)])
            require(case["files"][mapping]["bytes"] == case["files"][mapping + ".new"]["bytes"],
                    "reordered size")
            for key in ("verify", "reordered", "restored"):
                code, out, err = replies[key]
                require(not code and not err and json.loads(out) == expected, "verification")
            for fmt in outputs:
                code, out, err = replies["broken-" + fmt]
                require(code == 1 and not out and f"E_STALE_RTL: {fmt} expected 0x0a, found EOF" in err,
                        "corrupt entity")
        direct = case["replies"]["netmap"]
        for field, mode in (("definitions", "tables"), ("sources", "older")):
            code, out, err = direct[mode]
            require(code == 1 and not out and f"E_STALE_MAP: RTL map mismatch in {field}" in err, mode)
        require(direct["both"] == direct["tables"], "first error")
        for table in ("gates_cells", "rtlil_cells", "gates_wires", "rtlil_wires"):
            rows = [item[table] for item in case["coverage"].values()]
            require(sum(v[1] for v in rows) > 0 and all(0 <= v[1] <= v[0] for v in rows), "stale table")
    # Freeze every input, command argument, shifted trace count, output and raw reply.
    fingerprint = sha256(json.dumps(data["systems"], sort_keys=True).encode()).hexdigest()
    require(fingerprint == "074d4ea9ade143ca7473aba43ec525014fe8b4900bf75b85e377a7514cfe4253",
            "changed workload, artifacts or replies")


def metric(rows):
    require(len(rows) == 6, "incomplete permutation")
    ratios = sorted(b / sqrt(a*r) for a, b, r in rows)
    ratio = median(ratios)
    noise = exp(median(abs(log(a/r)) for a, _, r in rows))
    limit = max(1.05, noise)
    bounds = ratios[1], ratios[-2]
    lower = sum(b < min(a, r) for a, b, r in rows)
    refs = [median(row[1] / row[i] for row in rows) for i in (0, 2)]
    peak = {k: [median(v), max(v)] for k, v in zip("ABR", zip(*rows, strict=True), strict=True)}
    return dict(p50_p95=peak, ratio=ratio, noise=noise, lower=lower, references=refs, bounds=list(bounds),
                faster=noise <= 1.10 and ratio < 1/limit and lower >= 5 and max(refs) < 1,
                equivalent=noise <= 1.10 and .95 < bounds[0] and bounds[1] < 1.05,
                risk=noise > 1.10 or ratio > limit,
                tail=peak["B"][1] > max(peak["A"][1], peak["R"][1]) * max(1.10, noise))


def commands(runs, orders):
    require(runs.keys() == KEYS.keys(), "missing workload")
    for key, rows in runs.items():
        mapping = KEYS[key]
        require([r["order"] for r in rows] == orders, "order")
        for row in rows:
            require(set(row["values"]) == set("ABR"), "missing program")
            for values in row["values"].values():
                require(set(values) == {*OUTPUTS[mapping], mapping, *EXTRA[mapping]}, "missing command")
                yield from values.values()


def window(row, i):
    elapsed = 0
    for v in commands(row["runs"], ORDERS[:6]):
        require(v["private_core"] is True and v["affinity"] == [row["cpu"]] and v["cpu"] == row["cpu"]
                and min(v["wall"], v["cpu_ns"]) > 0 and 0 <= v["wait"] <= v["wall"], "bad timing")
        elapsed += v["wall"]
    results = {}
    waits = []
    for key, rows in row["runs"].items():
        results[key] = {}
        for group, phases in groups(KEYS[key]).items():
            matrix = {field: [[sum(r["values"][k][p][field] for p in phases) for k in "ABR"]
                              for r in rows] for field in (*METRICS, "wait")}
            wait = {k: sum(v[j] for v in matrix["wait"]) / sum(v[j] for v in matrix["wall"])
                    for j, k in enumerate("ABR")}
            waits.extend(wait.values())
            results[key][group] = dict(wait_fraction=wait, **{m: metric(matrix[m]) for m in METRICS})
    return dict(**environment(row, i, elapsed, max(waits)), results=results)


def decide(mapping, group, peaks, results):
    faster = group in ("delivery", "verify", "reordered", "tables") and mapping == "netmap"
    equivalent = mapping == "map"
    reasons, tails = [], {}
    if 10*peaks["B"] > 11*max(peaks["A"], peaks["R"]):
        reasons.append("peak")
    if faster and group != "delivery" and 5*peaks["B"] > 4*min(peaks["A"], peaks["R"]):
        reasons.append("peak target")
    for m in METRICS:
        both = [r[m] for r in results]
        if faster and not all(v["faster"] for v in both):
            reasons.append(m + " speed")
        if equivalent and not all(v["equivalent"] for v in both):
            reasons.append(m + " equivalence")
        if any(v["risk"] for v in both):
            reasons.append(m + " risk")
        hits = [i for i, v in enumerate(both, 1) if v["tail"]]
        if hits:
            tails[m] = hits
        if len(hits) == 2:
            reasons.append(m + " tail")
    return dict(peak_kib=peaks, stop=reasons, tails=tails)


def summarize(pair, rss, token):
    require(len(pair) == 2 and pair[0]["preflight"] != pair[1]["preflight"]
            and pair[0]["policy"] == pair[1]["policy"], "mixed windows")
    require(all(row["controls"] == token for row in [*pair, rss]), "workload mismatch")
    windows = [window(v, i) for i, v in enumerate(pair)]
    require(rss["cpu"] == 12, "peak CPU")
    for v in commands(rss["runs"], RSS_ORDERS):
        require(type(v) is int and v > 0, "bad peak")
    decisions = {}
    for key, rows in rss["runs"].items():
        mapping = KEYS[key]
        decisions[key] = {}
        for group, phases in groups(mapping).items():
            peaks = {k: max(r["values"][k][p] for p in phases for r in rows) for k in "ABR"}
            results = [w["results"][key][group] for w in windows]
            decisions[key][group] = decide(mapping, group, peaks, results)
    return dict(windows=windows, decisions=decisions, controls=token)


def inspect(root, *, save=False):
    path = root / "controls.json.gz"
    validate(read(path))
    series = root / "series"
    report = summarize([read(series / f"{i}.json.gz") for i in (1, 2)], read(series / "rss.json.gz"),
                       digest(path))
    target = series / "summary.json.gz"
    if save:
        write(target, report)
    require(report == read(target), "changed summary")
    return {f"{key}/{group}": v["stop"] for key, groups in report["decisions"].items()
            for group, v in groups.items() if v["stop"]}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", nargs="?", type=Path, default=HERE / "results")
    cli.add_argument("--save", action="store_true")
    args = cli.parse_args()
    print(json.dumps(inspect(args.root, save=args.save), indent=2))
