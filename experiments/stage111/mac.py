"""Independent 102-triplet recheck of observed 12-run MAC tail latencies."""
from collections import defaultdict
from contextlib import ExitStack
import csv
from itertools import permutations
import json
import os
from pathlib import Path
from shutil import copyfile
import sys
from tempfile import TemporaryDirectory
from time import time_ns

from ..stage72 import encode, require
from .__main__ import V1, cpu_state, session, writer
from .cases import Workload
from .report import sequence, summary


def schedule():
    orders = tuple(permutations(("old", "repeat", "plain")))
    for i in range(102):
        for mode in orders[i % 6]:
            yield i + 1, mode


def measure(old, plain, out):
    cpu, = os.sched_getaffinity(0)
    out.mkdir(parents=True)
    windows = []
    with TemporaryDirectory() as tmp, ExitStack() as stack:
        root = Path(tmp)
        work = Workload(root / "mac1", "mac1")
        for role, exe in (("old", old), ("repeat", old), ("plain", plain)):
            path = root / role.ljust(8, "_")
            copyfile(exe, path)
            path.chmod(0o755)
        write = writer(stack, out, "samples.csv", V1)
        for w in (1, 2):
            stats = dict(start=time_ns(), load=os.getloadavg(), cpu_start=cpu_state(cpu))
            for i, role in schedule():
                record = dict(window=w, case="mac1", round=i, mode=role)
                session(root / role.ljust(8, "_"), work, role, sequence(1, "mac1"), record, write)
            stats.update(end=time_ns(), load_end=os.getloadavg(), cpu_end=cpu_state(cpu))
            windows.append(stats)
    (out / "run.json").write_bytes(encode(windows))


def report(out):
    with (out / "samples.csv").open() as f:
        rows = csv.DictReader(f)
        for w in (1, 2):
            groups = defaultdict(list)
            for i, role in schedule():
                for step in sequence(1, "mac1"):
                    row = next(rows)
                    require((row["window"], row["round"], row["mode"], row["step"], row["case"])
                            == (str(w), str(i), role, step, "mac1"), "MAC order")
                    for field in ("wall", "cpu"):
                        groups[step, role, field].append(int(row[field]))
            for step in ("medium", "long", "repair"):
                print(w, step, json.dumps({role: {f: summary(groups[step, role, f])
                                                  for f in ("wall", "cpu")}
                                          for role in ("old", "repeat", "plain")}))
        require(next(rows, None) is None, "extra MAC records")


if __name__ == "__main__":
    if len(sys.argv) == 4:
        measure(*map(Path, sys.argv[1:]))
    elif len(sys.argv) != 2:
        raise SystemExit("usage: python3 -m experiments.stage111.mac [old plain] out")
    report(Path(sys.argv[-1]))
