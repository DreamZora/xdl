"""F18. Infer ports, count state and logic, reject stale outputs in two editing sequences."""
import argparse
import json
from pathlib import Path

from ...stage7d.measure import digest, version
from .runner import EDITS, experiment


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--revision", required=True, help="source revision used for this compiler")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    binary = args.compiler.resolve(strict=True)
    if args.json and args.json.resolve() == binary:
        cli.error("use a separate report path")
    report = dict(compiler=digest(binary), revision=args.revision,
                  tools=[version(binary, "--version"), version("iverilog", "-V"), version("yosys", "-V")],
                  options="synth -top Ram -flatten -noabc", edits={})
    for name, changes in EDITS.items():
        result = experiment(binary, changes)
        report["edits"][name] = result
        print(name, result["delta"])
    if digest(binary) != report["compiler"]:
        raise ValueError("compiler changed while measuring")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
