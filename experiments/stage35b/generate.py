"""Print one generated module, for example 65 6 --fused."""

import argparse

from . import CONFIGS, source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("width", type=int, choices=(32, 65))
    parser.add_argument("radix", type=int)
    parser.add_argument("--fused", action="store_true")
    args = parser.parse_args()
    if (args.radix, args.fused) not in CONFIGS:
        parser.error(f"expected (radix, fused) in {CONFIGS}")
    print(source(args.width, args.radix, args.fused), end="")


if __name__ == "__main__":
    main()
