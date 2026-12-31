"""Compare the optional resource report on the frozen RAM and Conv edits."""
import argparse
import json
from pathlib import Path
import platform
import sys

from ...stage7d.measure import digest, version
from .runner import run

BASE = Path(__file__).resolve().parents[2]
FROZEN = {
    "ram": ("stage8b/resources", "f4ca963500b59245bb05b62a82e86afd7edbc22ee6099ecd22bef7e9fe240c49"),
    "conv": ("conv/edits", "ff62b4bcf9c98d311cb124424b49162db35990d6f003e7dd9280c15cf0519901")
}


def evidence():
    result = {}
    for key, (folder, expected) in FROZEN.items():
        path = BASE / folder / "results.json"
        if digest(path) != expected:
            raise ValueError(f"changed reference: {path}")
        result[key] = json.loads(path.read_text())
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--quick", action="store_true", help="3 pairs, reuse pinned synthesis only")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    binary = args.compiler.resolve(strict=True)
    if args.json and args.json.resolve() == binary:
        cli.error("choose a separate report path")
    rounds = 3 if args.quick else 101
    hardware = [] if args.quick else [version("yosys", "-V"), version("iverilog", "-V")]
    result = dict(baseline="be5cfb157fbe", compiler_sha256=digest(binary),
                  tools=[version(binary, "--version"), sys.version.split()[0], *hardware],
                  system=platform.platform(), rounds=rounds, archives=FROZEN,
                  hardware="archive" if args.quick else "archive+rerun")
    result["runs"] = run(binary, evidence(), rounds, args.quick)
    if result["compiler_sha256"] != digest(binary):
        raise ValueError("compiler changed during run")
    for name, steps in result["runs"].items():
        for label, row in steps.items():
            if "cost" in row:
                print(name, label, len(row["cost"]["samples_ns"]), "pairs", row["changes"]["delta"])
    if args.json:
        args.json.write_text(json.dumps(result, sort_keys=True, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
