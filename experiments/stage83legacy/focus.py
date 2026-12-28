"""Repeat all adverse median time changes selected from the new 14-way screen."""
import argparse
import gzip
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage72 import require
from ..stage74 import digest, focus, report
from . import read


def measure(work, old, new):
    os.sched_setaffinity(0, {10})
    raw = read(work/"runs/runs.json.gz")
    table = report.validate(raw)
    tools = {k: (exe, work/k/"release/examples/stage74") for k, exe in (("base", old), ("test", new))}
    for tag, (exe, probe) in tools.items():
        require([digest(exe), digest(probe)] == [raw["tools"][tag][k] for k in ("compiler", "probe")],
                "wrong measurement program")
    record = dict(cpu=10, start_load=os.getloadavg(), tools=raw["tools"])
    print("Repeat", focus.select(table), flush=True)
    with TemporaryDirectory() as tmp:
        record["runs"] = focus.execute(Path(tmp), raw, table, tools)
    record["end_load"] = os.getloadavg()
    record["summary"] = focus.summarize(table, record["runs"])
    with (work/"runs/focus.json.gz").open("xb") as f:
        f.write(gzip.compress(json.dumps(record, sort_keys=True).encode(), mtime=0))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("work", "base", "candidate"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    measure(args.work.resolve(), args.base.resolve(), args.candidate.resolve())
