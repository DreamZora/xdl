"""Check binaries or collect the edit and replay samples without overlap."""
import argparse
import gzip
import os
from pathlib import Path

from ..stage72 import encode, require
from ..stage74 import digest, encoded
from ..stage83legacy import read
from ..stage86reuse import CPUS
from ..stage86reuse.measure import measure_programs
from ..stage87mixed.__main__ import collect
from . import engine_checks, identity, programs, verify_engines
from .delivery import deliver


def save(path, record):
    with path.open("xb") as dest:
        dest.write(gzip.compress(encoded(record), mtime=0))


def control(root, tools):
    root.mkdir(parents=True)
    ids = identity(tools)
    results = engine_checks(tools)
    print("engine replies", verify_engines(results))
    require(identity(tools) == ids, "program changed")
    save(root / "control.json.gz", dict(programs=ids, engines=results))


def measure(root, tools):
    gate = root / "control.json.gz"
    ids = identity(tools)
    data = read(gate)
    require(data["programs"] == ids, "mixed suites")
    verify_engines(data["engines"])
    info = dict(control=digest(gate), programs=ids)
    edit_tools = dict(A=tools["base"], R=tools["repeat"], B=tools["fast"])
    edit_ids = dict(A=ids["base"], R=ids["repeat"], B=ids["fast"])

    def check():
        require(identity(tools) == ids and digest(gate) == info["control"], "changed input")

    require(0 <= os.getloadavg()[0] < 12, "load before edits")
    windows = []
    for cpu in CPUS:
        print("Edits", cpu, flush=True)
        windows.append(measure_programs(edit_tools, edit_ids, info, cpu, check))
    save(root / "edits.json.gz", windows)
    require(0 <= os.getloadavg()[0] < 12, "load before playback")
    allowed = os.sched_getaffinity(0)
    try:
        collect(tools, root / "mixed.json.gz", expected_tools=ids)
    finally:
        os.sched_setaffinity(0, allowed)
    check()
    save(root / "delivery.json.gz", deliver(tools["fast"]))
    check()
    manifest = {name: digest(root / name) for name in ("control.json.gz", "edits.json.gz", "mixed.json.gz", "delivery.json.gz")}
    with (root / "manifest.json").open("xb") as dest:
        dest.write(encode(dict(programs=ids, files=manifest)))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("control", "measure"))
    cli.add_argument("work", type=Path)
    for path in ("base", "release", "llvm"):
        cli.add_argument(path, type=Path)
    args = cli.parse_args()
    binaries = programs(args.base.resolve(), args.release.resolve(), args.llvm.resolve())
    (control if args.action == "control" else measure)(args.work.resolve(), binaries)
