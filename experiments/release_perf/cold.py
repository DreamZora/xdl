"""Isolate source-only startup from the first two rows and their immediate repeat."""
import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage72 import require
from ..stage74 import order
from ..stage86reuse import CPUS
from ..stage87counter.__main__ import child, exchange
from ..stage87mixed import fixture, sha
from ..stage87mixed.checks import fingerprints, sequence
from ..stage87startup.__main__ import ready
from . import identity, programs
from .__main__ import save

CASES = ("alu", "pipe", "event")
MODES = ("direct", "ready")


def schedule():
    for cpu in CPUS:
        for i in range(1, 103):
            for mode in (MODES if i % 2 else MODES[::-1]):
                for name in CASES:
                    for label in order(0, i):
                        yield cpu, i, mode, name, "fast" if label == "test" else label


def first_three(name, folder=None):
    return [s for s in sequence(fixture(name, folder)) if s[0] in ("source", "cold", "reuse")]


def collect(tools):
    ids = identity(tools)
    result = dict(programs=ids, rows=[], loads={}, inputs={})
    with TemporaryDirectory() as tmp:
        tasks = {}
        for name in CASES:
            folder = Path(tmp) / name
            folder.mkdir()
            tasks[name] = first_three(name, folder)
            result["inputs"][name] = fingerprints(tasks[name])
        for cpu, i, mode, name, label in schedule():
            if str(cpu) not in result["loads"]:
                os.sched_setaffinity(0, {cpu})
                result["loads"][str(cpu)] = os.getloadavg()
            row = {}
            with child(Path(tmp) / name, tools[label], 0) as proc:
                if mode == "ready":
                    ready(proc)
                stat = Path(f"/proc/{proc.pid}/stat")
                for key, req, reply in tasks[name]:
                    raw, values = exchange(proc, req, False)
                    faults = int(stat.read_text().split()[9])
                    require(raw == reply, (cpu, i, mode, name, key))
                    if key != "source":
                        values["faults"] = faults - previous
                    previous = faults
                    row[key] = dict(values, response=sha(raw))
            result["rows"].append([cpu, i, mode, name, label, row])
    require(ids == identity(tools), "changed programs")
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ("out", "base", "release", "llvm"):
        cli.add_argument(arg, type=Path)
    options = cli.parse_args()
    tools = programs(options.base.resolve(), options.release.resolve(), options.llvm.resolve())
    save(options.out, collect(tools))
