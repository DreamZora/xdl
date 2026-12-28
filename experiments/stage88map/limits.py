"""Measure the single-definition and genuinely stale trace cases outside the paired windows."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from resource import getrusage, RUSAGE_CHILDREN
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic_ns

from ..stage74 import digest
from ..stage74.report import require
from ..stage74systems import _materialize
from ..stage79a.__main__ import watch
from ..stage82cores import private_group
from ..stage82cpu import CORES, CPUS
from ..stage83perf import reference
from . import BASE, FORMATS, HERE, OPTIONS, TRIAL

MODES = ("active", "older", "tables")
PROGRAMS = {"A": BASE, "B": TRIAL}
ORDERS = ("AB", "BA")
TOPS = {"single": "Ram", "r6c": "DmaSoc"}


def transplant(active, older):
    """Require a real source shift and keep every non-trace field unchanged."""
    new, old = active["definitions"], older["definitions"]
    require(new.keys() == old.keys() and active["sources"] != older["sources"], "source snapshot")
    counts = {}
    for symbol, current in new.items():
        fresh, saved = current["netlists"], old[symbol]["netlists"]
        require(fresh.keys() == saved.keys() == {"gates", "rtlil"}, symbol)
        counts[symbol] = {}
        for target, tables in fresh.items():
            require(tables.keys() == saved[target].keys() == {"cells", "wires"}, "tables")
            for field, entries in tables.items():
                previous = saved[target][field]
                require(entries.keys() == previous.keys(), field)
                shifts = 0
                for name, entry in entries.items():
                    if entry != previous[name]:
                        entry["source"]["line"] += 1
                        require(entry == previous[name], "only source lines may change")
                        shifts += 1
                counts[symbol][target + "_" + field] = [len(entries), shifts]
        current["netlists"] = saved
    require(sum(v[1] for row in counts.values() for v in row.values()) > 0, "unchanged traces")
    return counts


def fixture(name, root, binaries):
    if name == "r6c":
        args, _ = _materialize(name, root)
    else:
        shutil.copyfile(HERE.parents[1] / "examples/storage/ram.xdl", root / "Ram.xdl")
        args = ["Ram.xdl", "-P", "W=32", "-P", "D=1024"]
    sources = {p: p.read_bytes() for p in root.glob("*.xdl")}
    inputs = {p.name: digest(p) for p in (*sources, *root.glob("*.hex"))}
    files = {}

    def emit(fmt, filename):
        path = root / filename
        for program in binaries.values():
            path.unlink(missing_ok=True)
            job = subprocess.run([program, *args, "--emit", fmt, "-o", filename],
                                 cwd=root, check=True, capture_output=True, timeout=60)
            stamp = dict(bytes=path.stat().st_size, sha256=digest(path))
            require(not job.stdout and not job.stderr and files.setdefault(filename, stamp) == stamp, fmt)

    for fmt in FORMATS:
        emit(fmt, fmt)
    emit("netmap", "active")
    if name == "r6c":
        frozen = reference()["cases"][name]["artifacts"]
        require({**{f: files[f] for f in FORMATS}, "netmap": files["active"]} == frozen, name)
    try:
        for source, original in sources.items():
            source.write_bytes(b"\n" + original)
        emit("netmap", "older")
    finally:
        for source, original in sources.items():
            source.write_bytes(original)
    fresh = json.loads((root / "active").read_bytes())
    require(fresh["top"] == TOPS[name], name)
    for fmt in FORMATS:
        require(fresh["outputs"][fmt]["sha256"] == files[fmt]["sha256"], fmt)
    coverage = transplant(fresh, json.loads((root / "older").read_bytes()))
    path = root / "tables"
    path.write_text(json.dumps(fresh, ensure_ascii=False, indent=2) + "\n")
    files["tables"] = dict(bytes=path.stat().st_size, sha256=digest(path))
    return args, dict(files=files, inputs=inputs, coverage=coverage, results={}, samples=[])


def verify_result(mode, top, result):
    status, out, err = result
    if mode == "active":
        require(status == 0 and not err and json.loads(out) == dict(
            ok=True, top=top, verified=["map", *FORMATS]), mode)
    elif mode == "truncated":
        require(status == 1 and not out and "E_STALE_RTL: gates expected" in err, err)
    else:
        key = {"older": "sources", "tables": "definitions"}[mode]
        require(status == 1 and not out and f"E_STALE_MAP: RTL map mismatch in {key}" in err, err)


def run_case(name, root, binaries):
    args, data = fixture(name, root, binaries)
    gates = root / "gates"

    def check(identity, mode, *, truncated=False):
        current = "active" if mode == "truncated" else mode
        flags = ["--verify-map", current, *OPTIONS[2:]]
        cmd = ["/usr/bin/time", "-o", "rss", "-f", "%M", binaries[identity], *args, *flags]
        prior = getrusage(RUSAGE_CHILDREN)
        start = monotonic_ns()
        job = subprocess.run(cmd, cwd=root, timeout=90, capture_output=True)
        elapsed = monotonic_ns() - start
        after = getrusage(RUSAGE_CHILDREN)
        cpu = after.ru_utime - prior.ru_utime + after.ru_stime - prior.ru_stime
        rss = int((root / "rss").read_text().splitlines()[-1])
        actual = [job.returncode, job.stdout.decode(), job.stderr.decode()]
        verify_result(mode, TOPS[name], actual)
        require(data["results"].setdefault(mode, actual) == actual, (name, identity, mode))
        if not truncated:
            data["samples"].append(dict(role=identity, mode=mode, wall_ns=elapsed,
                                        cpu_ns=round(cpu * 1e9), peak_kib=rss))

    for order in ORDERS:
        for mode in MODES:
            for key in order:
                check(key, mode)
    size = gates.stat().st_size
    with gates.open("r+b") as f:
        f.seek(size - 1)
        last = f.read(1)
        f.truncate(size - 1)
    try:
        for key in binaries:
            check(key, "truncated", truncated=True)
            check(key, "tables", truncated=True)
    finally:
        with gates.open("ab") as f:
            f.write(last)
    for key in binaries:
        check(key, "active", truncated=True)
    for path, stamp in data["files"].items():
        require(digest(root / path) == stamp["sha256"], path)
    for path, stamp in data["inputs"].items():
        require(digest(root / path) == stamp, path)
    return data


def collect(binaries):
    def confirm():
        require({key: digest(path) for key, path in binaries.items()} == PROGRAMS, "binary identity")

    confirm()
    private_group()
    core = CORES[1]
    report = dict(cpu=core[0], programs=PROGRAMS, cases={})
    original = os.sched_getaffinity(0)
    stop = Event()
    with ThreadPoolExecutor(1) as pool:
        task = pool.submit(watch, core, set(CPUS), stop, record=report)
        try:
            os.sched_setaffinity(0, {core[0]})
            for name in TOPS:
                with TemporaryDirectory() as temp:
                    report["cases"][name] = run_case(name, Path(temp), binaries)
                    print(name, "complete", flush=True)
        finally:
            os.sched_setaffinity(0, original)
            stop.set()
            report["monitor_samples"] = task.result()
    confirm()
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("base", "trial", "out"):
        parser.add_argument("--" + key, type=Path, required=True)
    opts = parser.parse_args()
    result = collect({"A": opts.base.resolve(), "B": opts.trial.resolve()})
    with opts.out.open("x") as stream:
        json.dump(result, stream, indent=2, sort_keys=True)
        stream.write("\n")
