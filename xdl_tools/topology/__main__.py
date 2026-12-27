"""Resolve an XDL line to the template and static coordinates from its sidecar."""
import argparse
import json
from pathlib import Path

from . import origin


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("file", type=Path)
    cli.add_argument("line", type=int)
    cli.add_argument("--root", type=Path, default=Path("."))
    args = cli.parse_args()
    try:
        print(json.dumps(origin(args.file, args.line, root=args.root)))
    except (ValueError, OSError, KeyError, TypeError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
