"""Measure checksummed replay in fresh processes, alternating the first version."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
from statistics import median
import subprocess
from time import perf_counter_ns

from ..holdout import submitted
from ..stage33b.__main__ import digest
from ..stage39c import require
from . import FILES, HERE, WIDTHS
from .grade import command
from .oracle import vectors


def inputs(root, kind, width):
    path = root/f"{kind}-{width}.jsonl"
    rows, _ = vectors(kind, width)
    path.write_text("".join(json.dumps(row, sort_keys=True)+"\n" for row in rows))
    return path


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("report", type=Path)
    p.add_argument("--candidate", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--pairs", type=int, default=32)
    args = p.parse_args()
    if args.pairs < 2 or args.pairs % 2:
        p.error("give an even number of pairs >= 2")
    compiler = args.candidate.resolve(strict=True)
    record = json.loads(args.report.read_bytes())
    require(record["compilers"]["candidate"] == digest(compiler), "compiler changed since grading")
    root = args.out.resolve()
    root.mkdir(parents=True)
    samples = {}
    for kind in ("a", "b"):
        arms = []
        for name in (kind+"-plain", kind+"-native"):
            answer = record["answers"][name]
            label = "first" if answer["first"]["passed"] else "repair"
            require(label in answer and answer[label]["passed"], "no comparable answer for "+name)
            source = submitted(HERE/"answers")/name/label/FILES[kind]
            require(digest(source) == answer[label]["answer"], "submission changed")
            path = root/name
            path.mkdir()
            copyfile(source, path/FILES[kind])
            arms.append((name, path, answer[label]["cases"]))
        for w in (WIDTHS[0], WIDTHS[-1]):
            trace = inputs(root, kind, w)
            token = f"{kind}-{w}"
            timings = samples[token] = {name: [] for name, *_ in arms}
            for i in range(-2, args.pairs):
                for task, path, cases in (arms if not i % 2 else reversed(arms)):
                    args_run = command(task, compiler, w)+["--sim", trace, "--batch-size", "64"]
                    begin = perf_counter_ns()
                    proc = subprocess.run(args_run, cwd=path, timeout=30, capture_output=True, check=True)
                    elapsed = perf_counter_ns()-begin
                    require(not proc.stderr and sha256(proc.stdout).hexdigest() == cases[str(w)]["trace"],
                            "measured trace changed")
                    if i >= 0:
                        timings[task].append(elapsed)
            print(token, {task: median(ns) for task, ns in timings.items()})
    require(digest(compiler) == record["compilers"]["candidate"], "compiler changed during run")
    data = dict(report=digest(args.report), pairs=args.pairs, nanoseconds=samples)
    (root/"samples.json").write_text(json.dumps(data, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
