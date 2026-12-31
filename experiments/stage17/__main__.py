"""Compare the original compiler and candidate, then swap in the trial library."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from ..evidence_output import new_report, save_report
from ..stage7d.measure import digest, version
from . import SAMPLES, TARGETS
from .check import project, regression


def compare(original, changed, *, migrated):
    # The original sources must stay identical when only the compiler changes.
    # For migration compare the actual traces, not the emitted text.
    if original.keys() != SAMPLES.keys() or changed.keys() != SAMPLES.keys():
        raise ValueError("incomplete project set")
    for top, old in original.items():
        new = changed[top]
        for field in ("samples", "inputs", "outputs", "vectors", "pins"):
            if old[field] != new[field]:
                raise ValueError(f"{top}: changed {field}")
        if new["samples"] != SAMPLES[top] or set(new["hardware"]) != set(TARGETS):
            raise ValueError(f"{top}: incomplete replay")
        if (old["sources"] != new["sources"]) != migrated or bool(new["migration"]) != migrated:
            raise ValueError(f"{top}: unexpected source inventory")
        faults = {k: f["first"] for k, f in old["faults"].items()}
        if len(faults) != 2 or faults != {k: f["first"] for k, f in new["faults"].items()}:
            raise ValueError(f"{top}: missing or changed first difference")
        for target in TARGETS:
            if old["hardware"][target]["flops"] != new["hardware"][target]["flops"]:
                raise ValueError(f"{top}/{target}: review changed flip-flop count")


def run(compiler, baseline, jobs, historical=False):
    identity = digest(compiler)
    tools = {t: version(t, "-V") for t in ("yosys", "iverilog", "vvp")}
    report = dict(compiler=identity, version=version(compiler, "--version"), tools=tools)
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        pending = pool.submit(regression, compiler)
        for arm in ("original", "trial") if baseline else ("original",):
            # Start the two large array simulations early, each in its own directory.
            tasks = {top: pool.submit(project, compiler, top, arm == "trial", jobs, historical=historical)
                     for top in reversed(SAMPLES)}
            report[arm] = tasks
        report["r8"] = pending.result()
        for arm in ("original", "trial") if baseline else ("original",):
            report[arm] = {k: v.result() for k, v in report[arm].items()}
    if baseline:
        old = json.loads(baseline.read_bytes())
        if old["tools"] != tools or old["r8"] != report["r8"] or "trial" in old:
            raise ValueError("different external tools, R8 or baseline mode")
        compare(old["original"], report["original"], migrated=False)
        compare(report["original"], report["trial"], migrated=True)
        report["baseline"] = old["compiler"]
    if digest(compiler) != identity:
        raise ValueError("compiler changed during replay")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--original", action="store_true")
    mode.add_argument("--baseline", type=Path)
    parser.add_argument("--json", type=new_report, required=True)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--historical", action="store_true", help="use the original XNarrow snapshot")
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    old = args.baseline.resolve(strict=True) if args.baseline else None
    if args.jobs < 1:
        parser.error("need a positive job count")
    report = run(binary, old, args.jobs, args.historical)
    save_report(args.json, json.dumps(report, indent=2, sort_keys=True) + "\n")
    print("Matched R8, 5 projects,", sum(SAMPLES.values()), "samples on 9 paths per arm")


if __name__ == "__main__":
    main()
