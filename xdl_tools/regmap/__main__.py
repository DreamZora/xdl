"""Generate an XDL register bank, C/C++ and Rust bindings, map and test vectors."""
import argparse
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from . import load
from .design import design
from .software import header, manual, rust
from .vectors import vectors


def generate(source: Path, destination: Path):
    table = load(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_symlink() or (destination.exists() and
                                    (not destination.is_dir() or any(destination.iterdir()))):
        raise ValueError(f"{destination}: expected a new or empty output directory")
    with TemporaryDirectory(dir=destination.parent) as folder:
        root = Path(folder)
        for suffix, render in [("xdl", design), ("h", header), ("rs", rust), ("md", manual)]:
            (root / f"{table.module}.{suffix}").write_text(render(table), encoding="utf-8")
        with (root / f"{table.module}.jsonl").open("w", encoding="utf-8") as out:
            out.writelines(vectors(table))
        root.rename(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="local register table (TOML)")
    parser.add_argument("--out", type=Path, required=True, help="new or empty output directory")
    args = parser.parse_args()
    try:
        generate(args.source, args.out)
    except (OSError, ValueError) as exc:
        sys.exit(f"E_REGMAP: {args.source}: {exc}")


if __name__ == "__main__":
    main()
