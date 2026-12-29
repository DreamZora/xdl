"""Reuse the original collector for separate full-path windows, retaining all observations."""
import argparse
from pathlib import Path
from unittest.mock import patch

from ...stage74 import digest
from ...stage74.report import require
from ...stage82cores import private_group
from ...stage82delivery import read
from ...stage88release import __main__ as sampler
from ...stage88release.prepare import confirm, save
from ...stage88repeat import LIMIT
from . import identity, peaks, validate
from .review import BLOCKS, assess


def collect(root, mode):
    data = read(root / "controls.json.gz")
    validate(data)
    series = root / "series"
    stamp = dict(controls=digest(root / "controls.json.gz"), peak=digest(series / "rss.json.gz"),
                 programs=data["build"]["programs"])
    require(peaks(read(series / "rss.json.gz"), stamp["controls"]) == read(series / "peaks.json.gz"),
            "independent peaks differ")
    folder = series / mode
    folder.mkdir()
    original = sampler.rounds

    def repeat(*args):
        runs = original(*args)
        for _ in range(1, BLOCKS[mode]):
            for key, rows in original(*args).items():
                runs[key].extend(rows)
        return runs

    def check():
        require(identity(root) == data["build"] and digest(root / "controls.json.gz") == stamp["controls"]
                and digest(series / "rss.json.gz") == stamp["peak"], "changed build or inputs")
        for name, case in data["systems"].items():
            confirm(root / "systems" / name, case)

    check()
    audit = private_group()
    with patch.multiple(sampler, OUTPUTS={mode: sampler.OUTPUTS[mode]}, rounds=repeat):
        for group in range(1, LIMIT+1):
            quiet = []
            try:
                for index in range(2):
                    print(mode, "group", group, "window", index+1, flush=True)
                    row = sampler.timed(root, data["systems"], audit, index)
                    check()
                    save(folder / f"{group}-{index+1}.json.gz", dict(**stamp, group=group, **row))
                    env = assess(row, mode, index)
                    quiet.append(env["quiet"])
                    print(env, flush=True)
                if all(quiet):
                    return
            except Exception as error:
                save(folder / "failure.json.gz", dict(group=group, kind=type(error).__name__, error=str(error)))
                raise


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work", type=Path)
    cli.add_argument("mode", choices=tuple(BLOCKS))
    args = cli.parse_args()
    collect(args.work.resolve(), args.mode)
