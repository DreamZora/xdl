"""Collect strict verification fault checks, preserving the identity of earlier replays."""
import argparse
import gzip
import json
from pathlib import Path

from ..stage7d.measure import digest
from ..stage74.report import require
from ..stage88equivd.review import RESULT as HARDWARE
from ..stage88verify import PROGRAMS
from ..stage88verify.build import binary
from .matrix import collect
from .review import review
from .scope import boundary


def run(build, work):
    programs = {role: binary(build, role) for role in "AB"}
    require({k: digest(p) for k, p in programs.items()} == PROGRAMS, "wrong compiler")
    data = json.loads((work / "exports.json").read_bytes())
    data.update(boundary=boundary(build), hardware=dict(archive=digest(HARDWARE), new_replays=0),
                matrix=collect(programs, work))
    require({k: digest(p) for k, p in programs.items()} == PROGRAMS, "compiler changed")
    review(data)
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("build", "work", "out"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    record = run(args.build.resolve(), args.work.resolve())
    with args.out.open("xb") as stream:
        stream.write(gzip.compress(json.dumps(record, sort_keys=True).encode(), mtime=0))
