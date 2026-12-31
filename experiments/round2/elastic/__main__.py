"""Run C-F20 on the public three-stage chain and the tagged MAC pipeline."""
from argparse import ArgumentParser
import json
from pathlib import Path

from ...stage7d.measure import digest, version
from .trial import run_trial

MODES = ("explicit", "library", "boundary")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--quick", action="store_true", help="skip hardware, mappings and cold/warm edits")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binaries = {"interpreter": args.compiler.resolve(strict=True)}
    if args.orc:
        binaries["orc"] = args.orc.resolve(strict=True)
    if args.json and args.json.resolve() in binaries.values():
        parser.error("choose a separate report path")
    tools = [version(args.compiler, "--version")]
    if not args.quick:
        tools.extend((version("yosys", "-V"), version("iverilog", "-V"), version("vvp", "-V")))
    engines = {k: digest(v) for k, v in binaries.items()}
    result = dict(quick=args.quick, tools=tools, engines=engines, projects={})
    for top in ("Chain", "FixedPipe"):
        entries = result["projects"][top] = {}
        for mode in MODES:
            report = entries[mode] = run_trial(top, mode, binaries, args.quick)
            if report["vectors_sha256"] != entries["explicit"]["vectors_sha256"]:
                raise ValueError(f"different stimuli or expectations in {top} {mode}")
            print(top, mode, report["samples"], "samples", len(report["faults"]), "faults", flush=True)
    if engines != {k: digest(v) for k, v in binaries.items()}:
        raise ValueError("compiler changed during measurement")
    if args.json:
        args.json.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
