"""Interleave explicit-clock engines and probe the decoded event kernel separately."""
import argparse
import csv
import json
import os
from pathlib import Path
from statistics import median
import subprocess
from tempfile import TemporaryDirectory

from ..stage74 import encoded
from ..stage141ram.measure import sample
from .__main__ import COUNT, ENGINES, expected, prepare, require

ROUNDS = 12


def fixtures(name, rows, libs):
    jobs = {}
    top = name + ".xdl"
    units = [Path(lib).stem for lib in libs] + [name]
    for engine in ENGINES:
        req = dict(version=1, top=top, libs=libs, events=name, engine=engine)
        trace = expected(rows, engine)
        command = [top, "--events", name, "--batch-size", "257", "--engine", engine]
        for path in libs:
            command += ["--lib", path]
        jobs[engine, "cli"] = command, b"".join(map(encoded, trace))
        for phase in ("first", "hot"):
            hit = phase == "hot"
            reply = dict(version=1, top=name, ok=True, artifacts={}, timing_rebound=not hit,
                         plan_reused=hit, reused=units if hit else [], rebuilt=[] if hit else units)
            want = encoded(reply)[:-2] + b',"trace":' + encoded(trace)[:-1] + b'}\n'
            jobs[engine, phase] = encoded(req), want
    return jobs


def collect(root, exe, probe, cpu):
    cases, _, _ = prepare(root)
    jobs = {name: fixtures(name, *case) for name, case in cases.items()}
    for window in range(2):
        for i in range(ROUNDS):
            for name in (cases if window == 0 else reversed(cases)):
                _, libs = cases[name]
                for engine in (ENGINES if (i + window) % 2 == 0 else reversed(ENGINES)):
                    times = sample(root, exe, engine, jobs[name])
                    run = subprocess.run([probe, engine, name, name + ".xdl", *libs], cwd=root,
                                         check=True, stdout=subprocess.PIPE, timeout=60)
                    raw = json.loads(run.stdout)
                    require(raw["engine"] == engine and raw["events"] == COUNT, raw)
                    yield dict(cpu=cpu, window=window + 1, design=name, engine=engine, round=i + 1,
                               cli=times["cli"]["wall"], cli_cpu=times["cli"]["cpu"], launch=times["launch"],
                               first=times["first"]["wall"], hot=times["hot"]["wall"],
                               hot_cpu=times["hot"]["cpu"], peak_kib=times["peak_kib"],
                               first_init=raw["first"]["init_ns"], first_run=raw["first"]["replay_ns"],
                               reused_init=raw["hot"]["init_ns"], reused_run=raw["hot"]["replay_ns"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("probe", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    cpus = os.sched_getaffinity(0)
    require(len(cpus) == 1, "select one free CPU with taskset -c")
    with TemporaryDirectory() as tmp:
        records = list(collect(Path(tmp), args.compiler.resolve(strict=True),
                               args.probe.resolve(strict=True), next(iter(cpus))))
    with args.out.open("x") as dest:
        writer = csv.DictWriter(dest, list(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)
    for window in (1, 2):
        for design in ("meter", "Pe"):
            for engine in ENGINES:
                group = [r for r in records if (r["window"], r["design"], r["engine"]) == (window, design, engine)]
                keys = ("cli", "first", "hot", "first_init", "reused_run")
                print(window, design, engine, "median ms", *(f"{median(r[k] for r in group)/1e6:.3f}" for k in keys))


if __name__ == "__main__":
    main()
