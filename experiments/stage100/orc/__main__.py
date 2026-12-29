"""Run or audit the predeclared ORC comparison. CPU affinity belongs to the caller."""
import argparse
import csv
import json
import os
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
from time import time_ns

from ...independent_replay.__main__ import copies
from ...stage72 import encode, require
from ...stage87counter.__main__ import child, exchange
from . import CASES, SHORT, STEPS, controls, prepare
from .report import ORDERS, report, schedule

FIELDS = ("window", "round", "case", "mode", "step", "wall", "cpu", "first", "tail", "wait", "peak_kib")


def series(root, tools, kind):
    tasks = {}
    for name in CASES:
        path = root / name
        path.mkdir()
        tasks[name] = prepare(path, name)
    for window, number, case, mode, full in schedule(kind):
        engine = "orc" if mode == "orc" else "interpreter"
        tool = tools[{"plain": "base", "interpreter": "repeat", "orc": "fast"}[mode]]
        # One ordinary file per role. The latter two are copies of the same LLVM build.
        steps = STEPS if full else SHORT
        if number == 1 and case == next(iter(CASES)) and mode == ORDERS[0][0]:
            print("window", window, flush=True)
        with child(root / case, tool, int(full)) as proc:
            for key, (request, expected) in zip(steps, tasks[case][engine]):
                raw, timing = exchange(proc, request, False)
                require(raw == expected, f"{case} {mode} {key}: {raw[:640]!r}")
                status = Path(f"/proc/{proc.pid}/status").read_text().splitlines()
                peak = next(int(line.split()[1]) for line in status if line.startswith("VmHWM:"))
                yield dict(window=window, round=number, case=case,
                           mode=mode, step=key, peak_kib=peak, **timing)


def run(kind, plain, jit, out):
    cpus = sorted(os.sched_getaffinity(0))
    if kind == "measure":
        require(len(cpus) == 1 and os.getloadavg()[0] < 12, "check affinity and background load")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        tools = copies(root, plain, jit, jit)
        # The F62 helper makes two baseline copies. Use the spare for the LLVM interpreter.
        tools["repeat"].write_bytes(jit.read_bytes())
        checks = controls(tools["base"], tools["fast"])
        if kind == "check":
            count = sum(1 for _ in series(root, tools, kind))
            print(len(checks), "rejections and explicit retries;", count, "V1 requests")
            return
        out.mkdir(parents=True, exist_ok=False)
        info = dict(kind=kind, controls=checks, cpus=cpus, python=platform.python_version(),
                    kernel=platform.release(), plain_bytes=plain.stat().st_size, jit_bytes=jit.stat().st_size,
                    load=os.getloadavg(), start=time_ns())
        with (out / "samples.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(series(root, tools, kind))
        info["end"] = time_ns()
        (out / "run.json").write_bytes(encode(info))
    (out / "summary.json").write_bytes(encode(report(out)))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    subs = cli.add_subparsers(required=True, dest="command")
    subs.add_parser("report").add_argument("out", type=Path)
    for kind in ("check", "pilot", "measure"):
        sub = subs.add_parser(kind)
        sub.add_argument("plain", type=Path)
        sub.add_argument("jit", type=Path)
        if kind != "check":
            sub.add_argument("out", type=Path)
    args = cli.parse_args()
    if args.command == "report":
        print(json.dumps(report(args.out), indent=2))
    else:
        run(args.command, args.plain.resolve(), args.jit.resolve(), getattr(args, "out", None))


if __name__ == "__main__":
    main()
