"""Build an isolated, instrumented copy of the Rust interpreter."""
import argparse
from pathlib import Path

from . import build


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--srcdir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(build(args.srcdir, args.out))


if __name__ == "__main__":
    main()
