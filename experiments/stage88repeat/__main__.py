"""Run one to three full pairs, stopping solely on the first usable environment."""
import argparse
import os
from pathlib import Path
import shutil
from unittest.mock import patch

from ..stage74 import digest
from ..stage74.report import require
from ..stage82cores import private_group
from ..stage88generate.build import identity
from ..stage88release import __main__ as sampler
from ..stage88release.prepare import confirm, save
from . import LIMIT, admitted, frozen


def collect(source, work):
    require(os.geteuid() != 0, "ordinary account required")
    controls, stamp = frozen(source)
    work.mkdir(parents=True)
    out = work / "results"
    out.mkdir()
    for role in "AB":
        (work / role).symlink_to(source / role, target_is_directory=True)
    shutil.copytree(source / "systems", work / "systems")

    def check():
        require(stamp["controls"] == digest(source / "controls.json.gz")
                and stamp["peak"] == digest(source / "series/rss.json.gz")
                and identity(work) == controls["build"], "changed inputs")
        for name, case in controls["systems"].items():
            confirm(work / "systems" / name, case)

    check()
    audit = private_group()
    for group in range(1, LIMIT+1):
        pair = []
        try:
            for i in range(2):
                print("group", group, "window", i+1, flush=True)
                # Limit the outer loop to the original map path. Commands,
                # ordering, preflight, monitoring and time boundaries stay fixed.
                with patch.object(sampler, "OUTPUTS", {"map": sampler.OUTPUTS["map"]}):
                    row = sampler.timed(work, controls["systems"], audit, i)
                check()
                pair.append(row)
                save(out / f"{group}-{i+1}.json.gz", dict(**stamp, group=group, **row))
            if admitted(pair):
                print("first quiet pair", group, flush=True)
                return
            print("shared host", group, flush=True)
        except Exception as error:
            save(out / "failure.json.gz", dict(group=group, kind=type(error).__name__, error=str(error)))
            raise


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("work", type=Path)
    args = cli.parse_args()
    collect(args.source.resolve(), args.work.resolve())
