"""Replay independent cache vectors on Xumi."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from ..axi_lite.replay import simulation
from ..baselines import runner
from ..stage6a.oracle import vectors_text
from .. import r7
from . import vectors


def suite():
    groups = vectors.groups()
    rows = [row for group in groups.values() for row in group]
    return runner.interface(r7, rows), {k: len(v) for k, v in groups.items()}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    case, coverage = suite()
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        command = runner.project(work, cli.parse_args().compiler.resolve(), r7)
        (work/"vectors.jsonl").write_text(vectors_text(case))
        simulation(work, command, "interpreter", case.vectors)
        print(case.name, coverage)


if __name__ == "__main__":
    main()
