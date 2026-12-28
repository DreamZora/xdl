"""Check initial compilation then issue four private directories."""
import argparse
from pathlib import Path

from . import HERE, TOP, packet, public


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, required=True)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    args.out.mkdir(parents=True)
    for case in TOP:
        error = public(compiler, case, HERE/case)
        if error:
            raise ValueError(error)
        packet(case, args.out)
        print((args.out/case).resolve())


if __name__ == "__main__":
    main()
