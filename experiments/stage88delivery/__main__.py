"""Run the 88c measurement unchanged after a bounded preflight, on 88d artifacts."""
import argparse
import os
from pathlib import Path
import shutil
from unittest.mock import patch

from ..stage74 import digest
from ..stage74.report import require
from ..stage78perf import preflight
from ..stage82cores import private_group
from ..stage88generate.build import identity
from ..stage88release import __main__ as sampler
from ..stage88release.prepare import confirm, save
from ..stage88release.recheck import baseline
from . import LIMIT, inputs, screen


def collect(source, work):
    require(os.geteuid() != 0, "ordinary user required")
    original, _ = baseline()
    data, stamp, _ = inputs(source, original)
    work.mkdir(parents=True)
    output = work / "results"
    output.mkdir()
    for role in "AB":
        (work / role).symlink_to(source / role, target_is_directory=True)
    shutil.copytree(source / "systems", work / "systems")

    def check():
        require(stamp["controls"] == digest(source / "controls.json.gz")
                and stamp["peak"] == digest(source / "series/rss.json.gz")
                and identity(work) == data["build"], "changed build or evidence")
        for name, case in data["systems"].items():
            confirm(work / "systems" / name, case)

    def wait():
        for number in range(1, LIMIT+1):
            env = preflight()
            save(output / f"probe-{i+1}-{number}.json.gz", env)
            status = screen(env, i)
            print("window", i+1, "preflight", number, status, flush=True)
            if status["ready"] or number == LIMIT:
                return env

    check()
    audit = private_group()
    for i in range(2):
        try:
            # Only replace the preflight provider, not the timer, monitor or command runner.
            with patch.object(sampler, "preflight", wait):
                window = sampler.timed(work, data["systems"], audit, i)
            check()
            save(output / f"{i+1}.json.gz", dict(**stamp, **window))
        except Exception as error:
            save(output / "failure.json.gz",
                 dict(number=i+1, kind=type(error).__name__, error=str(error)))
            raise


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path, help="prepared 88d directory including independent peaks")
    cli.add_argument("work", type=Path, help="new directory")
    opts = cli.parse_args()
    collect(opts.source.resolve(), opts.work.resolve())
