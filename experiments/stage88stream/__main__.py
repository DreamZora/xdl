"""One isolated RSS run per delivery phase and the original two boundary pairs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event

from ..stage74 import digest
from ..stage74.report import require
from ..stage79a.__main__ import prepare, watch
from ..stage83edge.__main__ import collect as difference, review
from ..stage83perf.__main__ import check, run, setup
from ..stage88map import edges, limits
from . import HERE, PROGRAMS, SOURCES
from .ram import check_ram


def source(root):
    files = [root / name for name in ("Cargo.toml", "Cargo.lock", "build.rs")]
    files.extend((root / "src").rglob("*.rs"))
    hashes = {str(p.relative_to(root)): digest(p) for p in files}
    return sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


def identity(programs):
    binaries = {key: digest(path) for key, path in programs.items()}
    sources = {key: source(path.parents[2]) for key, path in programs.items()}
    require(binaries == PROGRAMS and sources == SOURCES, "wrong binaries or source")
    return dict(programs=binaries, sources=sources, patch=digest(HERE / "stream.patch"),
                rust=subprocess.check_output(["rustc", "-Vv"], text=True))


def peaks(report, programs):
    report["cases"] = {}
    for name in limits.TOPS:
        with TemporaryDirectory() as folder:
            data = limits.run_case(name, Path(folder), programs)
            report["cases"][name] = data
            print(name, "boundary complete", flush=True)
    with TemporaryDirectory() as folder:
        projects = prepare(Path(folder), programs["A"])
        report["workload"] = setup(projects, programs.values())
        report["delivery"] = {
            name: {role: run(name, item, exe, audit=None) for role, exe in programs.items()}
            for name, item in projects.items()
        }
        require(check(projects) == report["workload"], "delivery inputs changed")


def collect(programs):
    stamp = identity(programs)
    report = dict(**stamp)
    pair = list(programs.values())
    with TemporaryDirectory() as folder:
        report["edges"] = difference(*pair, Path(folder))
        review(report["edges"])
    report["mutations"] = edges.check(pair)
    report["ram"] = check_ram(pair)
    print("CLI and trace controls complete", flush=True)

    allowed = os.sched_getaffinity(0)
    cpu = report["cpu"] = min(allowed)
    path = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology/thread_siblings_list")
    group = report["core"] = list(map(int, path.read_text().strip().split(",")))
    require(cpu == group[0] and allowed - set(group), "need a separate monitor CPU")
    stop = Event()
    with ThreadPoolExecutor(1) as pool:
        task = pool.submit(watch, group, allowed, stop, record=report)
        try:
            os.sched_setaffinity(0, {cpu})
            peaks(report, programs)
        finally:
            stop.set()
            os.sched_setaffinity(0, allowed)
            report["monitor_samples"] = task.result()
    require(identity(programs) == stamp, "changed binaries or source")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("base", "trial", "out"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    require(not args.out.exists(), "output already exists")
    data = collect({"A": args.base.resolve(), "B": args.trial.resolve()})
    with args.out.open("xb") as stream:
        stream.write(gzip.compress(json.dumps(data, sort_keys=True).encode(), mtime=0))
