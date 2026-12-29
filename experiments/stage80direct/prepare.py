"""Materialize an isolated candidate. Never update an existing directory."""
import argparse
from pathlib import Path

from . import ORIGINAL, prepare

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=ORIGINAL)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        prepare(args.base, args.out)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
