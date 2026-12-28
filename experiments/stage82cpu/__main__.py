"""Execute a single two-window series on fixed cores as a non-root user."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from ..stage74 import digest
from ..stage78perf import preflight
from ..stage79a import PHASES, ORDERS
from ..stage79a.__main__ import deliver, policy, prepare, watch
from ..stage82cores import private_group
from ..stage82delivery import reference
from . import CORES, CPUS, partition_snapshot, require


def record(data, binaries, audit, mode, index, *, extra=None):
    core = CORES[index]
    cpu = core[0]
    original = os.sched_getaffinity(0)
    env = preflight()
    require(all(g in env["groups"] for g in CORES), "incorrect physical topology")
    row = dict(preflight=env, cpu=cpu, policy=policy(cpu), runs={}, mode=mode,
               host_cpus=os.sysconf("SC_NPROCESSORS_ONLN"))
    stop = Event()
    flags = []

    def check(pid):
        if mode == "partition":
            flags.append(partition_snapshot(pid))
        return audit(pid)

    with ThreadPoolExecutor(1) as pool:
        observer = pool.submit(watch, core, set(CPUS), stop, record=row)
        try:
            os.sched_setaffinity(0, {cpu})
            for name in PHASES:
                trials = row["runs"][name] = []
                for order in ORDERS:
                    values = {k: deliver(data[name], name, binaries[k], audit=check) for k in order}
                    trials.append(dict(order=order, values=values))
            if extra is not None:
                row["extra"] = extra(cpu, check)
        finally:
            os.sched_setaffinity(0, original)
            stop.set()
            row["samples"] = observer.result()
    row["end_policy"] = policy(cpu)
    row["partitions"] = flags
    return row


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("preview", "candidate", "out"):
        cli.add_argument("--"+key, type=Path, required=True)
    cli.add_argument("--mode", choices=("shared", "partition"), required=True)
    args = cli.parse_args()
    require(os.geteuid() != 0, "measure as the original user")
    a, b = args.preview.resolve(strict=True), args.candidate.resolve(strict=True)
    expected = reference()
    require([digest(a), digest(b)] == expected["binaries"], "wrong programs")
    audit = private_group()
    if args.mode == "partition":
        partition_snapshot()
    args.out.mkdir(parents=True)
    with TemporaryDirectory() as tmp:
        data = prepare(Path(tmp), a)
        for name, item in data.items():
            for binary in (a, b):
                deliver(item, name, binary, controls=True)
        for i in (0, 1):
            row = record(data, dict(A=a, B=b, R=a), audit, args.mode, i)
            row.update(binaries=[digest(a), digest(b)], cases={k: v[2] for k, v in data.items()})
            require(all(row[k] == v for k, v in expected.items()), "changed evidence")
            file = args.out/f"{i+1}.json"
            file.write_text(json.dumps(row, sort_keys=True)+"\n")
            print(args.mode, i+1, row["cpu"], row["monitor"], flush=True)


if __name__ == "__main__":
    main()
