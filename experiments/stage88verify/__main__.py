"""Run only the independent GNU time trials using the frozen 88c command runner."""
import argparse
import os
from pathlib import Path

from ..stage74 import digest
from ..stage74.report import require
from ..stage82delivery import read
from ..stage88release.__main__ import rounds
from ..stage88release.prepare import confirm, save
from .build import identity
from .review import peaks, validate


def collect(root):
    require(os.geteuid() != 0, "ordinary account required")
    controls = root / "controls.json.gz"
    token = digest(controls)
    data = read(controls)
    validate(data)

    def guard():
        require(digest(controls) == token and identity(root) == data["build"], "inputs changed")
        for name, case in data["systems"].items():
            confirm(root / "systems" / name, case)

    guard()
    folder = root / "series"
    folder.mkdir()
    os.sched_setaffinity(0, {2})
    rss = dict(cpu=2, controls=token, runs=rounds(root, data["systems"], None))
    guard()
    save(folder / "rss.json.gz", rss)
    summary = peaks(rss, token)
    save(folder / "peaks.json.gz", summary)
    print("stop", summary["stops"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    collect(cli.parse_args().root.resolve())
