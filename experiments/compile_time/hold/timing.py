"""Compare two plotter sources or replay the new source on two compilers."""

import argparse
from itertools import permutations
import json
import os
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.constant_math.hold.checks import trace
from experiments.constant_math.hold.timing import exchange, session
from experiments.stage39c import require
from .checks import FORMATS, HERE
from .fixtures import PLOT

ROUNDS = tuple(permutations(("old", "control", "new"))) * 17


def packets(work):
    top = "plot.xum"
    for i, case in enumerate(PLOT[:2]):
        (work/f"{i}.jsonl").write_text("".join(json.dumps(r)+"\n" for r in case.rows))

    def request(params, emit=(), sim=None):
        data = dict(version=1, top=top, params=params, emit=emit, no_source_comments=bool(emit))
        if sim:
            data["sim"] = sim
        return (json.dumps(data)+"\n").encode()

    return dict(open=request(PLOT[0].params, FORMATS),
                change=request(PLOT[1].params, FORMATS),
                replay=request(PLOT[1].params, sim="1.jsonl"),
                error=request(dict(MODE=3)),
                restore=request(PLOT[0].params, sim="0.jsonl"))


def measure(compiler, work, baseline=None):
    sources = {}
    for arm in ROUNDS[0]:
        folder = work/arm
        folder.mkdir()
        name = "new" if baseline or arm == "new" else "old"
        (folder/"plot.xum").write_bytes((HERE/"plot"/f"{name}.xum").read_bytes())
        sources[arm] = packets(folder)
    raw = {arm: {key: [] for key in (*requests, "peak_kib")} for arm, requests in sources.items()}
    reference = {}
    expected = dict(replay=trace(PLOT[1]), restore=trace(PLOT[0]))
    for order in ROUNDS:
        for arm in order:
            exe = compiler if baseline is None or arm == "new" else baseline
            started = perf_counter_ns()
            with session(exe, work/arm, "error") as proc:
                for key, request in sources[arm].items():
                    start = started if key == "open" else perf_counter_ns()
                    row, ns, peak = exchange(proc, request, start)
                    raw[arm][key].append(ns)
                    if key in expected:
                        require(row.get("trace") == expected[key], (key, arm))
                    elif key == "error":
                        err = row["diagnostic"]
                        require(not row["ok"] and err["code"] == "E_CONSTRAINT"
                                and err["params"]["MODE"] == 3, err)
                    else:
                        files = row["artifacts"]
                        require(set(files) == set(FORMATS) and files == reference.setdefault(key, files),
                                (arm, key))
                    if key != "error":
                        require(row["rebuilt"] == ([] if key == "replay" else ["plot"]), key)
                raw[arm]["peak_kib"].append(peak)
    return raw


def summarize(data):
    for key in data["old"]:
        for arm in ROUNDS[0]:
            xs = data[arm][key]
            require(len(xs) == len(ROUNDS) and min(xs) > 0, (key, arm))
            if key == "peak_kib":
                print(key, arm, max(xs))
                continue
            mid = median(xs)
            p95 = sorted(xs)[96]
            mad = median(abs(x-mid) for x in xs)
            print(key, arm, f"P50/P95/MAD (us): {mid/1000:.2f}/{p95/1000:.2f}/{mad/1000:.2f}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--compiler", type=Path, help="Collect a new window on Linux")
    parser.add_argument("--baseline", type=Path, help="Compare compilers on identical new source")
    args = parser.parse_args()
    if args.baseline and not args.compiler:
        parser.error("supply both --compiler and --baseline")
    if args.compiler:
        report = dict(cpu=sorted(os.sched_getaffinity(0)), start=os.getloadavg()[0])
        with TemporaryDirectory() as tmp:
            base = args.baseline.resolve(strict=True) if args.baseline else None
            if base:
                report["compare"] = "same source, different executables"
            report["samples"] = measure(args.compiler.resolve(strict=True), Path(tmp), base)
        report["end"] = os.getloadavg()[0]
        with args.file.open("x") as dest:
            print(json.dumps(report), file=dest)
    else:
        report = json.loads(args.file.read_text())
    summarize(report["samples"])


if __name__ == "__main__":
    main()
