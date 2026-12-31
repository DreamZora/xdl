"""Bind public logical library members to explicitly loaded physical implementations."""
import argparse
from pathlib import Path
import sys
import tempfile

from xumi_tools.extensions import resolve
from .build import build
from .schema import require


def command(argv):
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("top", type=Path)
    cli.add_argument("--extension", action="append", required=True, type=Path, metavar="DIR")
    cli.add_argument("--device", required=True)
    cli.add_argument("--out", type=Path, required=True, metavar="NEW_DIR")
    cli.add_argument("--compiler", required=True)
    cli.add_argument("--lib", action="append", default=[], type=Path)
    cli.add_argument("-P", dest="param", action="append", default=[], metavar="NAME=NUMBER")
    cli.add_argument("--select", action="append", default=[], metavar="PACKAGE.BINDING")
    cli.add_argument("--model", action="append", default=[], metavar="PACKAGE.BINDING=FILE")
    cli.add_argument("--verify", action="store_true", help="run Icarus on trusted digital models")
    args = cli.parse_args(argv)
    out = args.out
    require(not out.exists() and not out.is_symlink(), f"expected new directory {out}", "E_OUTPUT")
    selection = resolve(args.extension, base=Path.cwd())
    products = build(args, selection)
    require(resolve(args.extension, base=Path.cwd()).lock() == selection.lock(),
            "extension inputs changed during binding", "E_BIND")
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
            for name, data in products.items():
                (Path(tmp) / name).write_bytes(data)
            Path(tmp).rename(out)
    except OSError as exc:
        raise ValueError(f"E_OUTPUT: {exc}") from exc
    print(out / "binding.json")
    return 0


def main():
    try:
        return command(sys.argv[1:])
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"E_BIND: {exc}", file=sys.stderr)
        return 2
    except (KeyError, IndexError, TypeError) as exc:
        print(f"E_COMPILE: incompatible compiler records: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
