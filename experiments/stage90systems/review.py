"""Validate complete traces, child lifetimes and paired edit costs."""
import argparse
import gzip
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
from statistics import median

from xumi_tools.coverage import require, unique
from ..stage90reuse import CPU, MODES, PROGRAM, ROUNDS, STEPS, schedule, tree, update
from ..stage90reuse.review import compare
from . import Fixture

HERE = Path(__file__).resolve().parent


def identities():
    return {name: tree(Path(name), "*.py") for name in (
        "xumi_tools/editor", "xumi_tools/project", "experiments/stage90reuse",
        "experiments/stage90systems", "experiments/stage86edits", "experiments/editor")}


def check(case, system, index, rounds=ROUNDS):
    require(case["program"] == PROGRAM and case["cpu"] == CPU[index] and case["system"] == system,
            "program, CPU or workload")
    require(0 < case["start"] < case["end"] and len(case["load"]) == 2, "window")
    fixture = Fixture(system)
    require(case["inputs"] == {k: sha256(v).hexdigest() for k, v in fixture.files.items()}, "inputs")
    trace = sha256()
    exits = []
    for step, _, _, replies in fixture.changes(Path("/fixture"), rounds):
        exits.append(int(step.endswith("_error")))
        update(trace, Path("/fixture"), replies)
    samples = case["samples"]
    require([(k, s) for k, s, _ in samples] == list(schedule(index, rounds)), "edit schedule")
    require(all(type(n) is int and n > 0 for _, _, n in samples), "duration")
    runs = case["runs"]
    require(runs.keys() == MODES.keys(), "incomplete group")
    pid = runs["P"]["events"][0][1]
    pids = {pid, *(r["server"] for r in runs.values())}
    require(len(pids) == 5 and all(type(n) is int and n > 0 for n in pids), "PID collision")
    peaks = {}
    for k, run in runs.items():
        require(run["mode"] == MODES[k], "mode")
        memory = run["memory"]
        require(trace.hexdigest() == run["trace"] == memory["trace"], "diagnostics")
        expected = ([["+", pid]] + [["", pid]] * (len(exits) - 1) if k == "P"
                    else [["+-", None]] * len(exits))
        require(run["events"] == expected and run["shutdown"] == ("-" if k == "P" else ""),
                "child lifetime")
        rss, statuses = zip(*memory["rss_exit"], strict=True)
        require(list(statuses) == ([1] if k == "P" else exits), "exit status")
        editor = run["editor_kib"]
        require(all(type(n) is int and n > 0 for n in (*rss, editor)), "missing RSS")
        peaks[k] = [editor, max(rss), editor + max(rss)]

    edits = {}
    for step in STEPS:
        series = {key: [n for k, s, n in samples if (k, s) == (key, step)] for key in MODES}
        times = {k: [median(values), sorted(values)[ceil(.95 * rounds) - 1]]
                 for k, values in series.items()}
        edits[step] = dict(ns=times, **{k: compare(series, k, times) for k in "SP"})
    return dict(load=case["load"], peaks=peaks, edits=edits)


def review(directory):
    results = {k: [] for k in ("r6c", "n4b")}
    previous, inputs = 0, None
    for index, core in enumerate(CPU):
        for system in list(results)[::(1 if index == 0 else -1)]:
            path = directory / f"{system}-{core}.json.gz"
            case = json.loads(gzip.decompress(path.read_bytes()), object_pairs_hook=unique)
            identity = [case[k] for k in ("machine", "python", "sources")]
            require(inputs is None or inputs == identity, "changed environment")
            inputs = identity
            require(previous < case["start"], "overlapping runs")
            previous = case["end"]
            results[system].append(check(case, system, index))
    stops = {}
    for label in "SP":
        risks = []
        for system, windows in results.items():
            for step in STEPS:
                stats = [w["edits"][step][label] for w in windows]
                if not all(s["gain"] for s in stats) or all(s["tail_risk"] for s in stats):
                    risks.append(f"{system}.{step}")
            for i, group in enumerate(("editor", "compiler", "sum")):
                if all(p[label][i] > 1.10 * max(p[k][i] for k in "AR")
                       for p in (w["peaks"] for w in windows)):
                    risks.append(f"{system}.{group}")
        stops[MODES[label]] = risks
    return dict(results=results, stops=stops)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", type=Path, default=HERE / "rc2")
    print(json.dumps(review(parser.parse_args().directory), indent=2))
