"""Replay the trial components. --quick skips synthesis and hardware simulation."""

import argparse
from collections import Counter
import json
from pathlib import Path
from platform import python_version

from ..stage7d.measure import digest, version
from .cases import LIB
from .project import edits, refusals
from .replay import plans, trial


def inventory():
    return {str(p.relative_to(LIB)): digest(p)
            for folder in ("trial", "examples") for p in sorted((LIB / folder).iterdir())
            if p.suffix in (".xdl", ".jsonl")}


def run(binary, orc=None, quick=False):
    tools = dict(compiler=digest(binary), version=version(binary, "--version"), python=python_version())
    if orc:
        tools.update(orc=digest(orc))
    if not quick:
        tools.update(iverilog=version("iverilog", "-V"), yosys=version("yosys", "-V"))
    report = dict(tools=tools, quick=quick, files=inventory(), refusals=refusals(binary),
                  edits=edits(binary), cases={})
    for case, mutated in plans():
        key = case.key + ("_fault" if mutated else "")
        try:
            result = trial(binary, orc, quick, case, mutated)
        except Exception as exc:
            raise RuntimeError(f"{key}: {exc}") from exc
        report["cases"][key] = result
    if (inventory() != report["files"] or tools["compiler"] != digest(binary)
            or orc and tools["orc"] != digest(orc)):
        raise ValueError("compiler or library changed during replay")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xdl"))
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    orc = args.orc.resolve(strict=True) if args.orc else None
    if args.json and args.json.resolve() in {binary, orc, *(LIB / p for p in inventory())}:
        parser.error("use a separate output file")
    report = run(binary, orc, args.quick)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    rows = report["cases"].values()
    cases = [r for r in rows if not r["first_difference"]]
    print(len(cases), "positive cases,", sum(r["rows"] for r in cases), "samples/events,",
          len(rows)-len(cases), "faults,", len(report["refusals"]), "expected refusals")
    print("ORC", dict(Counter(r["orc"] for r in rows)))
    print("hardware:", "not run" if args.quick else f"{8*len(rows)} pre/post-synthesis replays passed")


if __name__ == "__main__":
    main()
