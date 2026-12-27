"""Explicitly obtain only the pinned model sources and license from upstream."""

import argparse
from urllib.request import urlopen
from pathlib import Path

from . import MODELS, verified


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", choices=MODELS)
    parser.add_argument("out", type=Path, help="new source directory")
    args = parser.parse_args()
    entry = MODELS[args.release]
    base = f"https://raw.githubusercontent.com/YosysHQ/yosys/{entry['commit']}/"
    if args.out.exists():
        parser.error("expected a new directory")
    files = {}
    for name, digest in entry["sha256"].items():
        with urlopen(base + name, timeout=45) as response:
            files[name] = verified(response.read(), digest, name)
    args.out.mkdir(parents=True)
    for name, data in files.items():
        path = args.out / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data)
    print(args.out / "techlibs")


if __name__ == "__main__":
    main()
