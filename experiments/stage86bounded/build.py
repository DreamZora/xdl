"""Build the bounded cache experiment with the pinned RC2 static flags."""
import argparse
from pathlib import Path

from ..stage86reuse.build import build
from . import PATCH


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    build(cli.parse_args().root.resolve(), PATCH)
