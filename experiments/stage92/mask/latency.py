"""Measure a fresh export and a checked 2048-sample invocation in balanced pairs."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from random import Random
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ...stage78lang.replay import digest, require
from . import DEFAULT, HERE, ROOT
from .replay import run

REPORT = HERE / "latency.json"
WIDTHS = (8, 32, 64, 65)
N = 2048
PAIRS = 32
LIBRARIES = {"frozen": DEFAULT, "tree": HERE / "optimization"}


def vectors(w):
    rng = Random(920 + w)
    for _ in range(N):
        old, new, mask = (rng.getrandbits(w) for _ in range(3))
        selected = (old & ~mask) | (new & mask)
        yield dict(inputs=dict(prior=old, replacement=new, mask=mask),
                   expect=dict(merged=selected, changed=int(selected != old)))


def time_pairs(work, exe, w):
    rows = list(vectors(w))
    stream = work / "input.jsonl"
    stream.write_text("".join(json.dumps(r) + "\n" for r in rows))
    result = dict(input=digest(stream))
    for operation, opts in (("sv", ["--emit", "sv", "--no-source-comments"]),
                            ("sim", ["--sim", stream, "--batch-size", "128"])):
        references = {}
        pairs = []
        for i in range(-1, PAIRS):
            values = {}
            for key in (list(LIBRARIES) if i % 2 == 0 else list(reversed(LIBRARIES))):
                cmd = [exe, HERE / "Unit.xum", "--library-root", LIBRARIES[key], "-P", f"W={w}", *opts]
                t = perf_counter_ns()
                data = run(work, *cmd, notice=w not in (8, 32))
                values[key] = perf_counter_ns() - t
                if i < 0:
                    if operation == "sim":
                        lines = data.splitlines()
                        require(json.loads(lines.pop()) == dict(status="ok", engine="interpreter",
                                                                checked=N, samples=N), w)
                        for j, (line, row) in enumerate(zip(lines, rows, strict=True), 1):
                            require(json.loads(line) == dict(sample=j, after=row["expect"], before=None), j)
                    else:
                        require("module Unit(" in data and "assign changed" in data, w)
                    references[key] = sha256(data.encode()).hexdigest()
                require(sha256(data.encode()).hexdigest() == references[key], (operation, key, i))
            if i >= 0:
                pairs.append([values["frozen"], values["tree"]])
        result[operation] = dict(sha256=references, pairs_ns=pairs)
    return result


def summarize(report):
    for w in WIDTHS:
        data = report["cases"][str(w)]
        for op in ("sv", "sim"):
            pairs = data[op]["pairs_ns"]
            require(len(pairs) == PAIRS and all(a > 0 and b > 0 for a, b in pairs), w)
            if op == "sim":
                require(len(set(data[op]["sha256"].values())) == 1, w)
            print(w, op, "medians ms", *(round(median(row)/1e6, 3) for row in zip(*pairs)),
                  "paired ratio", round(median(b/a for a, b in pairs), 3))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    parser.add_argument("--run", type=Path)
    args = parser.parse_args()
    if args.run:
        exe = args.compiler.resolve(strict=True)
        report = dict(compiler=digest(exe), affinity=sorted(os.sched_getaffinity(0)),
                      samples=N, cases={}, load_1m=[os.getloadavg()[0]])
        with TemporaryDirectory() as tmp:
            for w in WIDTHS:
                report["cases"][str(w)] = time_pairs(Path(tmp), exe, w)
        report["load_1m"].append(os.getloadavg()[0])
        require(report["compiler"] == digest(exe), "compiler changed")
        args.run.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
        summarize(report)
    else:
        for path in (REPORT, HERE / "repeat.json"):
            print(path.name)
            summarize(json.loads(path.read_text()))


if __name__ == "__main__":
    main()
