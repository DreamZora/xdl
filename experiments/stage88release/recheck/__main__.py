"""Keep all original commands and wall-clock boundaries, admitting each window once."""
import argparse
import os
from pathlib import Path
import shutil
from unittest.mock import patch

from ...stage74 import digest
from ...stage74.report import require
from ...stage78perf import preflight
from ...stage82cores import private_group
from .. import __main__ as original
from ..build import identity
from ..prepare import confirm, save
from . import TOKEN, admission, baseline


class Refused(Exception):
    pass


def collect(source, work):
    require(os.geteuid() != 0, "ordinary user required")
    controls, _ = baseline()
    data = controls["systems"]
    work.mkdir(parents=True)
    output = work / "results"
    output.mkdir()
    for role in "AB":
        (work / role).symlink_to(source / role, target_is_directory=True)
    shutil.copytree(source / "systems", work / "systems")

    def check():
        require(digest(source / "controls.json.gz") == TOKEN
                and identity(work) == controls["build"], "changed build or controls")
        for name, case in data.items():
            confirm(work / "systems" / name, case)

    def screen():
        env = preflight()
        gate = admission(env)
        save(output / f"gate{number}.json.gz",
             dict(controls=TOKEN, number=number, preflight=env, gate=gate))
        print("window", number, gate, flush=True)
        if not gate["admitted"]:
            raise Refused
        return env

    check()
    audit = private_group()
    for number in (1, 2):
        try:
            # Only intercept the preflight call, before the original sampler
            # pins either thread or launches any timed process.
            with patch.object(original, "preflight", screen):
                row = original.timed(work, data, audit, number-1)
            check()
            save(output / f"{number}.json.gz", dict(controls=TOKEN, **row))
        except Refused:
            return
        except Exception as error:
            save(output / "failure.json.gz",
                 dict(number=number, kind=type(error).__name__, error=str(error)))
            raise


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path, help="first group's build and prepared systems")
    cli.add_argument("work", type=Path, help="new repeat directory")
    opts = cli.parse_args()
    collect(opts.source.resolve(), opts.work.resolve())
