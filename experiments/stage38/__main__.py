"""Verify a common pair of compiler builds across stages 35 and 36."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from . import FIELDS, check


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--candidate", type=Path, required=True)
    for stage in FIELDS:
        parser.add_argument("--stage"+stage, type=Path, required=True, metavar="REPORT")
    args = parser.parse_args()
    binaries = [sha256(p.read_bytes()).hexdigest() for p in (args.compiler, args.candidate)]
    reports = {stage: check(stage, getattr(args, "stage"+stage).read_bytes(), *binaries)
               for stage in FIELDS}
    print(json.dumps(dict(baseline=binaries[0], candidate=binaries[1], reports=reports), indent=2))


if __name__ == "__main__":
    main()
