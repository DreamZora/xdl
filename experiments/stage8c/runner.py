"""Validate dual-clock projects and source-level faults against independent calendars."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from collections import Counter
from functools import partial
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory

from ..stage7d.measure import digest, version
from . import ROOT, designs
from .hardware import hardware
from .oracle import workload
from .simulation import FAULTS, project, reject, simulate


def run_case(job, *, compiler, quick):
    name, design = job
    fault, edits = None, ()
    events, report = workload(design, quick or name in FAULTS)
    if name in FAULTS:
        _, file, before, after, fault = FAULTS[name]
        edits = file, (before, after)
        # The directed prefix is identical for quick and full workloads.
        events = events[:fault[0]]
        report = dict(project=design.name, file=file, before=before, after=after,
                      events=len(events), expected_first=fault)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        command = project(work, compiler, design, *edits)
        report["interpreter"] = simulate(work, command, design, events, fault)
        if not quick:
            report["hardware"] = hardware(work, command, design, events, fault)
    return name, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    parser.add_argument("--quick", action="store_true", help="2D per stream, no physical output replay")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--json", type=Path, help="write complete evidence to this file")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    tools = dict(python=platform.python_version(), compiler_sha256=digest(compiler))
    if not args.quick:
        tools.update(iverilog=version("iverilog", "-V"), vvp=version("vvp", "-V"),
                     yosys=version("yosys", "-V"))
    with TemporaryDirectory() as tmp:
        invalid = reject(Path(tmp), compiler)
    jobs = [(d.name, d) for d in designs()] + [(n, x[0]) for n, x in FAULTS.items()]
    cases, faults, totals = {}, {}, Counter()
    run = partial(run_case, compiler=compiler, quick=args.quick)
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for name, report in pool.map(run, jobs):
            if name in FAULTS:
                faults[name] = report
            else:
                cases[name] = report
                totals.update(report["totals"])
                totals.update(events=report["events"])
            print(name, report["events"], "events", flush=True)
    if tools["compiler_sha256"] != digest(compiler):
        raise ValueError("compiler changed during test")
    result = dict(mode="quick" if args.quick else "full", tools=tools, totals=dict(totals),
                  cases=cases, invalid=invalid, faults=faults)
    if args.json:
        args.json.write_text(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False)+"\n")
    print(result["mode"], totals["events"], "clean events,", len(invalid), "rejections,",
          len(faults), "first differences")
