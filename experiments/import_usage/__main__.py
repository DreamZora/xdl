"""Replay imported Xumi designs in fresh project directories."""

import argparse
import json
from pathlib import Path

from ..legacy_release import ROOT as V1
from ..stage7d.measure import digest, version
from ..syntax.verify_rtl import ROOT
from .cases import plans
from .replay import files, inventory, negatives, relocation, smoke, trial


def run(compiler, orc, quick):
    inputs = {p: digest(V1 / p) for p in files()}
    tools = dict(compiler=digest(compiler), version=version(compiler, "--version"))
    if orc:
        tools["orc"] = digest(orc)
    if not quick:
        tools.update(iverilog=version("iverilog", "-V"), yosys=version("yosys", "-V"))
    report = dict(tools=tools, quick=quick, inventory=inventory(compiler), examples=smoke(compiler),
                  negatives=negatives(compiler), relocation=relocation(compiler), cases={})
    for case, mutated in plans():
        key = case.key + ("_fault" if mutated else "")
        try:
            report["cases"][key] = trial(compiler, orc, quick, case, mutated)
        except Exception as exc:
            raise RuntimeError(f"{key}: {exc}") from exc
    if tools["compiler"] != digest(compiler) or orc and tools["orc"] != digest(orc):
        raise ValueError("compiler changed during replay")
    if inputs != {p: digest(V1 / p) for p in files()}:
        raise ValueError("library or example changed during replay")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--quick", action="store_true", help="skip Yosys and Icarus")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    orc = args.orc.resolve(strict=True) if args.orc else None
    protected = {base / p for p in files() for base in (V1, ROOT, ROOT / "experiments")}
    if args.json and args.json.resolve() in {binary, orc, *protected}:
        parser.error("choose a separate report path")
    result = run(binary, orc, args.quick)
    if args.json:
        args.json.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    rows = result["cases"].values()
    positive = [c for c in rows if c["first_difference"] is None]
    print(len(positive), "cases,", sum(c["samples"] for c in positive), "samples,",
          len(rows)-len(positive), "faults,", len(result["negatives"]), "refusals")
    print("ORC", "passed" if orc else "not run")
    print("hardware", "not run" if args.quick else f"{len(rows)*8} pre/post-synthesis replays passed")


if __name__ == "__main__":
    main()
