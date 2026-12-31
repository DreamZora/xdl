"""Replay logical standard-library calls, fixed alternatives and isolated faults."""

import argparse
from collections import Counter
import json
from pathlib import Path
from platform import python_version
from tempfile import TemporaryDirectory

from ..legacy_release import source
from ..stage7d.measure import digest, version
from ..stage13 import MASK_BEFORE, library
from ..syntax.verify_rtl import ROOT
from .cases import EXAMPLES, GROUPS, LIB, REF, defaults, plans
from .project import boundaries, module
from .runner import trial


def inventory(rc1=False):
    files = {module(name) for group in GROUPS.values() for name in group}
    files.update([LIB.parent / "trial.xum", Path("examples/clocks/level.jsonl")])
    # Archive only the logical manifests used in this cohort. Later libraries
    # have separate regressions and cannot change these original six inputs.
    files.update(LIB / (key + ".xum") for key in GROUPS)
    for folder in (EXAMPLES, REF):
        files.update(folder / p.name for p in source(folder).iterdir() if p.suffix in (".xum", ".jsonl"))
    return {str(p): digest(library(source(p), "rc1" if rc1 else False)) for p in files}


def run(binary, orc=None, quick=False, rc1=False):
    tools = dict(compiler=digest(binary), version=version(binary, "--version"), python=python_version())
    if orc:
        tools.update(orc=digest(orc))
    if not quick:
        tools.update(iverilog=version("iverilog", "-V"), yosys=version("yosys", "-V"))
    files = inventory(rc1)
    with TemporaryDirectory(prefix="xumi-std-") as temp:
        refusals = boundaries(Path(temp), binary, defaults(), rc1=rc1)
    cases = {}
    for case, variant in plans():
        key = f"{case.key}/{variant}"
        try:
            cases[key] = trial(binary, orc, quick, case, variant, rc1=rc1)
        except Exception as exc:
            raise RuntimeError(f"{key}: {exc}") from exc
    if files != inventory(rc1) or tools["compiler"] != digest(binary) or orc and tools["orc"] != digest(orc):
        raise ValueError("compiler or library changed during replay")
    return dict(tools=tools, quick=quick, files=files, refusals=refusals, cases=cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--rc1", action="store_true", help="use the archived XMaskMerge for RC1 replay")
    parser.add_argument("--quick", action="store_true", help="skip hardware simulation and synthesis")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    orc = args.orc.resolve(strict=True) if args.orc else None
    archives = {Path(__file__).resolve().with_name("results.json"), MASK_BEFORE.parents[1] / "after22.json"}
    protected = {base / p for p in inventory() for base in (ROOT, ROOT / "experiments")}
    if args.json and (args.json.resolve() in {binary, orc, MASK_BEFORE, *archives, *protected}
                      or any(args.json.resolve().is_relative_to(base / LIB)
                             for base in (ROOT, ROOT / "experiments"))):
        parser.error("use a separate output file")
    report = run(binary, orc, args.quick, rc1=args.rc1)
    if args.json:
        args.json.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    rows = report["cases"].values()
    for variant in ("group", "explicit"):
        selected = [r["samples"] for r in rows if r["variant"] == variant]
        print(variant, len(selected), "cases,", sum(selected), "samples/events")
    print(sum(r["variant"] == "fault" for r in rows), "faults,", len(report["refusals"]), "expected refusals")
    print("ORC", dict(Counter(r["engines"]["orc"]["status"] for r in rows)))
    print("hardware", "not run" if args.quick else f"{8*len(rows)} pre/post-synthesis replays passed")


if __name__ == "__main__":
    main()
