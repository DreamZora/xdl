"""Simulate a trusted mapped JSON design with explicit, independently expected events."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from .runner import replay


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("contract_path", metavar="CONTRACT", type=Path)
    cli.add_argument("--netlist", type=Path, required=True)
    cli.add_argument("--vectors", type=Path, required=True, help="complete JSONL events")
    cli.add_argument("--model-root", type=Path, help="trusted files named and pinned by the contract")
    cli.add_argument("--receipt", type=Path, help="independent SHA-256 digests of contract, netlist and vectors")
    try:
        report = replay(**vars(cli.parse_args()))
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError,
            OverflowError, subprocess.TimeoutExpired) as exc:
        print(f"E_REPLAY: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
