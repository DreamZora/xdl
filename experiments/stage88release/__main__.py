"""Collect two fixed windows and a separate peak series after functional checks."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from hashlib import sha256
import os
from pathlib import Path
import subprocess
from threading import Event

from ..stage74 import digest
from ..stage74.report import require
from ..stage78perf import preflight
from ..stage79a import ORDERS
from ..stage79a.__main__ import measured, policy, watch
from ..stage82cores import private_group
from ..stage82cpu import CORES, CPUS
from ..stage82delivery import read
from ..stage83perf import RSS_ORDERS
from ..stage88map import SYSTEMS
from . import EXTRA, OUTPUTS, flags
from .build import binary, identity
from .prepare import confirm, save, stamp, truncate
from .review import validate


def execute(folder, cmd, expected, audit):
    code, out, err = expected
    if audit is None:
        p = subprocess.run(["/usr/bin/time", "-o", "peak", "-f", "%M", *cmd],
                           cwd=folder, capture_output=True, timeout=60)
        require([p.returncode, p.stdout.decode(), p.stderr.decode()] == expected, cmd[-2:])
        rss = int((folder / "peak").read_text().splitlines()[-1])
        require(rss > 0, "missing peak")
        return rss
    error = sha256(err.encode()).hexdigest() if code else None
    values, stdout = measured(folder, cmd, audit=audit, error_sha256=error)
    del values["rss"]  # The Python parent's peak may leak through wait4.
    require(stdout == out.encode(), "wrong reply")
    return values


def delivery(folder, case, mapping, program, audit):
    command = [program, *case["args"]]
    values = {}
    for fmt in (*OUTPUTS[mapping], mapping):
        path = folder / fmt
        path.unlink()
        values[fmt] = execute(folder, [*command, "--emit", fmt, "-o", fmt], [0, "", ""], audit)
        require(stamp(path) == case["files"][fmt], fmt)
    for mode in EXTRA[mapping]:
        answer = case["replies"][mapping][mode]
        with truncate(folder / "gates") if mode == "broken-gates" else nullcontext():
            values[mode] = execute(folder, command + flags(mapping, mode), answer, audit)
    return values


def rounds(root, data, audit):
    a = binary(root, "A")
    programs = dict(A=a, B=binary(root, "B"), R=a)
    runs = {}
    for name in SYSTEMS:
        folder = root / "systems" / name
        for mapping in OUTPUTS:
            key = name + "/" + mapping
            rows = runs[key] = []
            for order in (ORDERS[:6] if audit else RSS_ORDERS):
                values = {k: delivery(folder, data[name], mapping, programs[k], audit) for k in order}
                rows.append(dict(order=order, values=values))
                print(key, order, flush=True)
    return runs


def timed(root, data, audit, index):
    core = CORES[index]
    cpu = core[0]
    allowed = os.sched_getaffinity(0)
    row = dict(cpu=cpu, policy=policy(cpu), preflight=preflight())
    require(all(g in row["preflight"]["groups"] for g in CORES), "unexpected topology")
    stop = Event()
    with ThreadPoolExecutor(1) as pool:
        task = pool.submit(watch, core, set(CPUS), stop, record=row)
        try:
            os.sched_setaffinity(0, {cpu})
            row["runs"] = rounds(root, data, audit)
        finally:
            os.sched_setaffinity(0, allowed)
            stop.set()
            row["samples"] = task.result()
    row["end_policy"] = policy(cpu)
    return row


def collect(root, mode):
    require(os.geteuid() != 0, "use ordinary account")
    controls = root / "controls.json.gz"
    report = read(controls)
    validate(report)
    data = report["systems"]
    token = digest(controls)

    def guard():
        require(token == digest(controls) and report["build"] == identity(root), "changed inputs")
        for name in SYSTEMS:
            confirm(root / "systems" / name, data[name])

    guard()
    audit = private_group()
    result = root / "series"
    result.mkdir(exist_ok=True)
    if mode == "peaks":
        require(not (result / "rss.json.gz").exists(), "peak samples already exist")
        os.sched_setaffinity(0, {2})
        print("independent peaks", flush=True)
        rss = rounds(root, data, None)
        guard()
        save(result / "rss.json.gz", dict(controls=token, cpu=2, runs=rss))
        return
    require(not any((result / f"{i}.json.gz").exists() for i in (1, 2)), "windows already exist")
    for i in (0, 1):
        print("window", i + 1, flush=True)
        row = timed(root, data, audit, i)
        guard()
        save(result / f"{i+1}.json.gz", dict(controls=token, **row))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("mode", choices=("peaks", "windows"))
    opts = cli.parse_args()
    collect(opts.root.resolve(), opts.mode)
