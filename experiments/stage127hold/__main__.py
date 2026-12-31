"""Reproduce the reservation holdout and paired relay edits."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .checks import reservations, thermal_edits


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("compiler", type=Path)
    xumi = cli.parse_args().compiler.resolve(strict=True)
    with TemporaryDirectory() as work:
        seat = reservations(xumi, Path(work))
        relay = thermal_edits(xumi, Path(work))
    print(json.dumps(dict(reservations=seat, thermal=relay), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
