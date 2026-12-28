"""Rebuild the two independent decisions and compare the names of failed checks."""
import argparse
from pathlib import Path

from ...stage72 import encode
from . import FOLDER, review

cli = argparse.ArgumentParser(description=__doc__)
cli.add_argument("folder", type=Path, nargs="?", default=FOLDER)
print(encode(review(cli.parse_args().folder)).decode(), end="")
