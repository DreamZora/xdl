"""Verify both independent physical captures and optionally compare the paired archive."""
import argparse
import json
from pathlib import Path

from xumi_tools.coverage import require
from . import HERE, LATENCY, combine


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in LATENCY:
        parser.add_argument("--"+key, type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    results = combine({k: getattr(args, k) for k in LATENCY})
    if args.compare:
        require(results == json.loads((HERE/"results.json").read_text()), "paired evidence changed")
        print("68 matched 405 accepted writes and detected six physical faults")
    else:
        print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
