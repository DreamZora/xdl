"""Replay the bridge, MMIO device, wired pair and processor on both RTL paths."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..syntax.verify_rtl import run
from .faults import connections, mutations
from .replay import TOPS, relocation, run_top


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--orc", type=Path, help="Also require explicit LLVM ORC execution")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binaries = dict(interpreter=args.compiler.resolve(strict=True))
    if args.orc:
        binaries["orc"] = args.orc.resolve(strict=True)

    def fingerprints():
        return {engine: sha256(binary.read_bytes()).hexdigest() for engine, binary in binaries.items()}

    builds = fingerprints()
    tools = [run(Path.cwd(), *cmd).splitlines()[0] for cmd in
             ((binaries["interpreter"], "--version"), ("iverilog", "-V"), ("yosys", "-V"))]
    report = dict(binaries=builds, tools=tools, tops={})
    for top in TOPS:
        with TemporaryDirectory() as tmp:
            result = run_top(Path(tmp), top, binaries)
            result["faults"] = mutations(Path(tmp), top, binaries)
            report["tops"][top] = result
            print(f"{top}: {result['samples']} samples on {', '.join(result['engines'])}, "
                  "SV, V and both synthesized netlists")
    with TemporaryDirectory() as tmp:
        report["relocation"] = relocation(Path(tmp), binaries)
        report["invalid"] = connections(Path(tmp), binaries)
    faults = sum(len(top["faults"]) for top in report["tops"].values())
    print(f"Relocated clear word, {faults} hardware mutations and 4 wiring faults checked")
    if builds != fingerprints():
        raise ValueError("compiler changed during replay")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
