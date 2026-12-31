"""Recompute the per-edit comparisons from both raw windows."""
import argparse
import gzip
import json
from math import exp, log, sqrt
from pathlib import Path
from statistics import median

from xumi_tools.coverage import require, unique
from ..stage90editor.latency import summary
from . import (CPU, HERE, MODES, PROGRAM, ROUNDS, STEPS, WORKSPACE, expected_trace, schedule,
               starts, statuses, tree)


def read(directory):
    return [json.loads(gzip.decompress((directory / f"window{i}.json.gz").read_bytes()),
                       object_pairs_hook=unique) for i in (1, 2)]


def compare(series, label, percentiles):
    a, r, b = (series[k] for k in ("A", "R", label))
    triples = list(zip(a, r, b, strict=True))
    noise = exp(median(abs(log(y / x)) for x, y, _ in triples))
    threshold = max(1.05, noise)
    ratio = median(z / sqrt(x * y) for x, y, z in triples)
    refs = [median(z / ref for ref, z in zip(base, b, strict=True)) for base in (a, r)]
    faster = sum(z < min(x, y) for x, y, z in triples)
    tail = percentiles[label][1] / max(percentiles[k][1] for k in "AR")
    return dict(noise=noise, ratio=ratio, refs=refs, faster=faster, tail=tail,
                noisy=noise > 1.10, regression=ratio > threshold, tail_risk=tail > max(1.10, noise),
                gain=noise <= 1.10 and ratio < 1 / threshold and max(refs) < 1 and faster >= 81)


def session(data, mode, trace):
    require(data["mode"] == mode, "wrong session mode")
    memory = data["memory"]
    require(data["diagnostics"] == memory["diagnostics"] == trace, "diagnostics or versions")
    child = data["events"][0][1]
    require((type(child) is int and child > 0) if mode == "persistent" else child is None,
            "expected one persistent child")
    expected = [[starts(mode, step, i == 0), child]
                for i, step in enumerate(("open",) * 3 + STEPS * ROUNDS)]
    require(data["events"] == expected and data["shutdown"] == ("-" if child else ""),
            "child lifetime")
    sizes, exits = zip(*memory["kib_exit"], strict=True)
    require(list(exits) == statuses(mode, ROUNDS), "child exit sequence")
    editor = data["editor_kib"]
    require(all(type(v) is int and v > 0 for v in (editor, *sizes)), "missing RSS")
    return dict(starts=len(sizes), kib=dict(editor=editor, compiler=max(sizes),
                                           sum=editor + max(sizes)))


def window(data, index, trace):
    require(data["program"] == PROGRAM and data["cpu"] == CPU[index], "program or CPU")
    require(data["inputs"]["workspace"] == tree(WORKSPACE), "workspace")
    require(data["start_ns"] < data["end_ns"] and len(data["load"]) == 2, "window metadata")
    rows = data["samples"]
    require([(row[0], row[1]) for row in rows] == list(schedule(index)), "missing or reordered edit")
    for _, _, sent, received, checked in rows:
        require(0 < sent < received <= checked and all(type(n) is int
                for n in (sent, received, checked)), "invalid time boundary")
    sessions = data["sessions"]
    require(sessions.keys() == MODES.keys(), "missing service")
    pids = [s["pid"] for s in sessions.values()] + [sessions["P"]["events"][0][1]]
    require(len(set(pids)) == 5 and all(type(n) is int and n > 0 for n in pids), "PID overlap")
    usage = {k: session(sessions[k], mode, trace) for k, mode in MODES.items()}
    times = {k: [(step, ns) for label, step, _, _, ns in rows if label == k] for k in MODES}
    quantiles = {k: summary(dict(samples_ns=values)) for k, values in times.items()}
    comparisons = {}
    for label in "SP":
        edits = {}
        for step in STEPS:
            series = {k: [ns for s, ns in values if s == step] for k, values in times.items()}
            edits[step] = compare(series, label, {k: q[step] for k, q in quantiles.items()})
        risks = [key for key, value in usage[label]["kib"].items()
                 if value > 1.10 * max(usage[k]["kib"][key] for k in "AR")]
        comparisons[label] = dict(edits=edits, memory_risks=risks)
    return dict(cpu=data["cpu"], load=data["load"], usage=usage, p50_p95_ns=quantiles,
                comparisons=comparisons)


def review(raw):
    first, second = raw
    require(first["end_ns"] <= second["start_ns"], "overlapping windows")
    for key in ("inputs", "python", "system"):
        require(first[key] == second[key], f"changed {key}")
    trace = expected_trace(ROUNDS)
    windows = [window(data, i, trace) for i, data in enumerate(raw)]
    stops = {}
    for label in "SP":
        cases = [w["comparisons"][label] for w in windows]
        reasons = []
        for step in STEPS:
            edits = [w["edits"][step] for w in cases]
            for key in ("noisy", "regression"):
                if any(edit[key] for edit in edits):
                    reasons.append(f"{step}.{key}")
            if not all(edit["gain"] for edit in edits):
                reasons.append(f"{step}.no_repeat_gain")
            if all(edit["tail_risk"] for edit in edits):
                reasons.append(f"{step}.tail")
        repeats = set.intersection(*(set(w["memory_risks"]) for w in cases))
        stops[MODES[label]] = reasons + ["memory." + key for key in sorted(repeats)]
    return dict(windows=windows, stops=stops)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", type=Path, default=HERE / "rc2")
    args = parser.parse_args()
    print(json.dumps(review(read(args.directory)), indent=2))
