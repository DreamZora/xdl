"""Measure two complete windows or check all expectations without collecting timings."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event

from ..stage74 import digest
from ..stage74.report import require
from ..stage78perf import choose, preflight
from ..stage79a import ORDERS
from ..stage79a.__main__ import measured, policy, watch
from ..stage79events import write
from .inputs import prepare
from .report import programs, summarize, validate


def identity(path):
    full = path.resolve(strict=True)
    exe = full/"release/examples/stage82"
    info = json.loads((full/"manifest.json").read_bytes())
    require(digest(exe) == info["binary"] and exe.stat().st_size == info["bytes"], "changed binary")
    return exe, info


def trial(folder, exe, case, cpu=None):
    usage, raw = measured(folder, [exe, "good"])
    row = json.loads(raw)
    # wait4 includes the pre-exec image on Linux. Keep it separate from VmHWM.
    usage["fork_rss"] = usage.pop("rss")
    record = {**usage, **row}
    validate(record, case, cpu)
    return record


def warm(work, cases, binaries):
    out = {}
    for name, case in cases.items():
        directory = work/name
        out[name] = {}
        for k in "AB":
            exe = binaries[k]
            trial(directory, exe, case)
            bad = subprocess.run([exe, "bad"], cwd=directory, capture_output=True, timeout=60)
            require(bad.returncode == 1 and not bad.stdout and bad.stderr.decode() == case["fault"],
                    f"wrong first difference: {name} {k} {bad.stderr[:120]}")
            out[name][k] = bad.stderr.decode()
    return out


def window(work, cases, binaries):
    env = preflight()
    choice = choose(env)
    print("preflight", choice, flush=True)
    group = choice["best_group"]
    cpu = group[0]
    allowed = os.sched_getaffinity(0)
    row = dict(preflight=env, cpu=cpu, policy=policy(cpu), runs={})
    done = Event()
    with ThreadPoolExecutor(1) as pool:
        observer = pool.submit(watch, group, allowed, done)
        try:
            os.sched_setaffinity(0, {cpu})
            for name, case in cases.items():
                runs = row["runs"][name] = []
                for order in ORDERS:
                    values = {k: trial(work/name, binaries[k], case, cpu) for k in order}
                    runs.append(dict(order=order, values=values))
                print("completed", name, len(runs), flush=True)
        finally:
            done.set()
            os.sched_setaffinity(0, allowed)
            row["samples"] = observer.result()
    row["end_policy"] = policy(cpu)
    return row


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--baseline", type=Path, required=True)
    cli.add_argument("--candidate", type=Path, required=True)
    modes = cli.add_mutually_exclusive_group(required=True)
    modes.add_argument("--smoke", action="store_true")
    modes.add_argument("--out", type=Path)
    args = cli.parse_args()
    a, ref = identity(args.baseline)
    b, opt = identity(args.candidate)
    builds = dict(A=ref, B=opt)
    print(programs(builds), flush=True)
    binaries = dict(A=a, B=b, R=a)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        cases = prepare(work)
        if args.smoke:
            print(warm(work, cases, binaries))
            return
        args.out.mkdir(parents=True)
        for i in (1, 2):
            faults = warm(work, cases, binaries)
            row = window(work, cases, binaries)
            row.update(cases=cases, builds=builds, faults=faults)
            for name, case in cases.items():
                require(all(digest(work/name/p) == h for p, h in case["files"].items()), "changed inputs")
            require(identity(args.baseline) == (a, ref) and identity(args.candidate) == (b, opt), "binary")
            write(args.out/f"{i}.json.gz", row)
            print("excluded", summarize(row)["excluded"], flush=True)


if __name__ == "__main__":
    main()
