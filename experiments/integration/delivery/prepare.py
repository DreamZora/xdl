"""Run the frozen behavior controls, then the independent GNU time series on CPU 2."""
import argparse
from pathlib import Path
from unittest.mock import patch

from ...stage88generate import __main__ as memory
from ...stage88release import prepare as controls
from . import identity, peaks, validate


def prepare(build, root):
    root.mkdir(parents=True)
    for name in ("A", "B", "build.json"):
        (root / name).symlink_to(build / name)
    with patch.object(controls, "identity", identity):
        controls.prepare(root)
    with patch.multiple(memory, identity=identity, peaks=peaks, validate=validate):
        memory.collect(root)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("build", type=Path)
    cli.add_argument("work", type=Path)
    args = cli.parse_args()
    prepare(args.build.resolve(), args.work.resolve())
