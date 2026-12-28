"""Change only the pinned program identity in the stage 83 driver."""
import argparse
import os
from pathlib import Path
import sys
from unittest.mock import patch

from ...stage74.report import require
from ...stage83perf import __main__ as driver
from .. import PROGRAMS, SOURCES
from ..__main__ import identity


def collect(base, trial, out):
    binaries = {"A": base, "B": trial}
    expected = identity(binaries)
    # The original driver hashes sources relative to its working directory.
    with patch.object(driver, "BASE", PROGRAMS["A"]), patch.object(
        sys, "argv", ["stage83perf", "--base", str(base), "--trial", str(trial), "--out", str(out)]
    ):
        os.chdir(trial.parents[2])
        require(driver.identity(base, trial)["source"] == SOURCES["B"], "trial identity")
        driver.main()
    require(identity(binaries) == expected, "changed inputs")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("base", "trial", "out"):
        cli.add_argument("--" + key, type=Path, required=True)
    args = cli.parse_args()
    collect(args.base.resolve(), args.trial.resolve(), args.out.resolve())
