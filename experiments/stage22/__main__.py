"""Replay logical standard-library calls, fixed alternatives and isolated faults."""

import argparse
from collections import Counter
import json
from pathlib import Path
from platform import python_version
from tempfile import TemporaryDirectory

from ..stage7d.measure import digest, version
from ..syntax.verify_rtl import ROOT
from .cases import EXAMPLES, GROUPS, LIB, REF, defaults, plans
from .project import boundaries, module
from .runner import trial


def inventory():
    files = {module(name) for group in GROUPS.values() for name in group}
    files.update([LIB.parent / "trial.xdl", Path("examples/clocks/level.jsonl")])
    # Archive only the logical manifests used in this cohort. Later libraries
    # have separate regressions and cannot change these original six inputs.
    files.update(LIB / (key + ".xdl") for key in GROUPS)
    for folder in (EXAMPLES, REF):
        files.update(p.relative_to(ROOT) for p in (ROOT / folder).iterdir() if p.suffix in (".xdl", ".jsonl"))
    return {str(p): digest(ROOT / p) for p in files}


def run(binary, orc=None, quick=False):
    tools = dict(compiler=digest(binary), version=version(binary, "--version"), python=python_version())
    if orc:
        tools.update(orc=digest(orc))
    if not quick:
        tools.update(iverilog=version("iverilog", "-V"), yosys=version("yosys", "-V"))
    files = inventory()
    with TemporaryDirectory(prefix="xdl-std-") as temp:
        refusals = boundaries(Path(temp), binary, defaults())
    cases = {}
    for case, variant in plans():
        key = f"{case.key}/{variant}"
        try:
            cases[key] = trial(binary, orc, quick, case, variant)
        except Exception as exc:
            raise RuntimeError(f"{key}: {exc}") from exc
    if files != inventory() or tools["compiler"] != digest(binary) or orc and tools["orc"] != digest(orc):
        raise ValueError("compiler or library changed during replay")
    return dict(tools=tools, quick=quick, files=files, refusals=refusals, cases=cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xdl"))
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--quick", action="store_true", help="skip hardware simulation and synthesis")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    orc = args.orc.resolve(strict=True) if args.orc else None
    if args.json and (args.json.resolve() in {binary, orc, *(ROOT / p for p in inventory())}
                      or args.json.resolve().is_relative_to(ROOT / LIB)):
        parser.error("use a separate output file")
    report = run(binary, orc, args.quick)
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
