"""Replay the frozen R3 corpus through actual old and pipelined Xumi cores."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from ...interrupts import local as old
from ...mcu import replay
from ...stage7d.measure import digest, version
from .. import baseline, local as new
from . import ARCHIVE, PROFILES, schedule, workloads
from .events import inspect


def batch(work, engines, cases, pipe, profile):
    rows, spans = [], []
    for case in cases:
        start = len(rows)
        rows.extend(schedule(case, pipe, profile, rows[-1][1] if rows else None))
        spans.append((case, start, len(rows)))

    def audit(actual):
        summary = {"firmware": Counter(), "stops": Counter()}
        cycles = {}
        for case, start, end in spans:
            result = inspect(case, actual[start:end], pipe, profile)
            summary["stops" if case.fault else "firmware"].update(result)
            if not case.fault:
                cycles[case.name] = result["cycles"]
        return summary | dict(cycles=cycles)

    unit = new if pipe else old
    design = replay.leaf(work, unit, directory="rv32")
    try:
        report, _ = replay.run(work, engines, design, rows, quick=True, audit=audit)
    except ValueError as error:
        name = design[0].name
        match = re.search(r"sample (\d+)", str(error))
        if match and "commit " not in str(error):
            sample = int(match[1])
            for case, start, end in spans:
                if start < sample <= end:
                    name += f"/{case.name}, local sample {sample-start}"
                    break
        raise ValueError(f"{profile}/{name}: {error}") from error
    return report


def check(engines, linker, quick):
    tools = {k: dict(sha256=digest(v), version=version(v, "--version")) for k, v in engines.items()}
    with TemporaryDirectory() as tmp:
        cases, counts = workloads(Path(tmp), linker)
    report = dict(tools=tools, archive_sha256=digest(ARCHIVE), instructions=counts, profiles={},
                  stops=[case.name for case in cases if case.fault])
    for profile in (["fast"] if quick else PROFILES):
        wait, delay, error = PROFILES[profile]
        pair = dict(request_wait=wait, response_wait=delay, poison_discarded=error)
        for pipe, top in ((False, "IrqCore32"), (True, "PipeCore32")):
            with TemporaryDirectory() as tmp:
                result = batch(Path(tmp), engines, cases, pipe, profile)
            pair[top] = result
            print(profile, top, result["samples"], "samples", result["observations"]["firmware"],
                  flush=True)
        report["profiles"][profile] = pair

    # Also run the ten-word workload through R6b.1's independently frozen
    # event checker on real pin observations from each selected engine.
    if new.PROGRAM != baseline.PROGRAM:
        raise ValueError("R6b.1 program changed")
    rows = new.dependencies(memory_wait=2, stalled=True, error=True)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        design = replay.leaf(work, new, directory="rv32")
        report["dependencies"], _ = replay.run(
            work, engines, design, rows, quick=True, audit=lambda actual: baseline.audit(actual, overlap=True))
    if any(digest(v) != tools[k]["sha256"] for k, v in engines.items()):
        raise ValueError("compiler changed during replay")
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--orc", type=Path, help="also require explicit ORC")
    cli.add_argument("--quick", action="store_true", help="only run fast profile and short program")
    cli.add_argument("--json", type=Path)
    cli.add_argument("--linker", default="ld.lld-21")
    args = cli.parse_args()
    engines = {"interpreter": args.compiler.resolve(strict=True)}
    if args.orc:
        engines["orc"] = args.orc.resolve(strict=True)
    if args.json and args.json.resolve() in engines.values():
        cli.error("choose a separate report path")
    report = check(engines, args.linker, args.quick)
    if args.json:
        args.json.write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
