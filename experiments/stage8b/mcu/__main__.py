"""Check the pre-migration MCU memory workloads and optionally export bytes and accesses."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, help="write memory-only cases to this JSON file")
    parser.add_argument("--build", action="store_true", help="also rebuild the RV32 ELFs with LLVM")
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        result = summary(work=Path(temp) if args.build else None, export=args.export)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
