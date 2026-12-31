"""Replay hand-scheduled precise traps. Mutations always run on the selected engines."""
import argparse
import json
from pathlib import Path
import platform

from ...stage7d.measure import digest, version
from ...syntax.verify_rtl import ROOT
from .check import SOURCES, TOP, faults, positive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--quick", action="store_true", help="omit hardware replay")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    engines = {"interpreter": args.compiler.resolve(strict=True)}
    if args.orc:
        engines["orc"] = args.orc.resolve(strict=True)
    inputs = {Path(p).name: ROOT/p for p in SOURCES} | engines
    if args.json and args.json.resolve() in inputs.values():
        parser.error("choose a report path separate from the compiler and circuit")

    def hashes():
        return {name: digest(path) for name, path in inputs.items()}

    before = hashes()
    tools = {k: version(v, "--version") for k, v in engines.items()}
    tools["python"] = platform.python_version()
    if not args.quick:
        tools.update(iverilog=version("iverilog", "-V"), vvp=version("vvp", "-V"),
                     yosys=version("yosys", "-V"))
    result = dict(top=TOP, versions=tools, fingerprints=before, quick=args.quick,
                  engines=list(engines), faults=faults(engines))
    print(TOP, *engines, len(result["faults"]), "source faults verified", flush=True)
    result.update(positive(engines, args.quick))
    if hashes() != before:
        raise ValueError("compiler or circuit changed during replay")
    if args.json:
        args.json.write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")
    print(TOP, result["samples"], "cycles", result["events"], *result.get("hardware", {}))


if __name__ == "__main__":
    main()
