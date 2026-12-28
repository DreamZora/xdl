"""Repeat the separate GNU time run in a private scheduling group."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage82delivery.memory import measure, summary
from . import private_group


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("preview", "candidate"):
        cli.add_argument("--"+key, type=Path, required=True)
    cli.add_argument("--cpu", type=int, required=True)
    args = cli.parse_args()
    private_group()
    os.sched_setaffinity(0, {args.cpu})
    with TemporaryDirectory() as tmp:
        data = measure(Path(tmp), args.preview.resolve(), args.candidate.resolve())
        summary(data)
        print(json.dumps(data, sort_keys=True, indent=2))
