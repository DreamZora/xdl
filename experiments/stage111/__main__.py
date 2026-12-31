"""Collect checked V1 and native timings without instrumenting the compiler."""
import argparse
from contextlib import ExitStack
import csv
import json
import os
from pathlib import Path
import platform
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns, time_ns

from ..stage72 import encode, require
from ..stage74 import encoded
from ..stage87counter.__main__ import child, exchange
from ..stage100.orc import controls
from .cases import CASES, LENGTHS, Workload
from .report import sequence, schedule, audit

PREFIX = ["window", "case", "round", "mode"]
V1 = PREFIX + ["step", "launch", "wall", "cpu", "wait", "peak_kib"]
KERNEL = PREFIX + ["nodes", "build_ns", "plan_ns", "decode_ns", "init_ns", "prepare_ns",
                   "first_ns", "first_check_ns", "reused_init_ns", "reused_ns", "reused_check_ns"]


def checked(proc, work, engine, key):
    request, expected = work.calls[engine][key]
    raw, elapsed = exchange(proc, request, False)
    require(raw == expected, f"{work.name} {key} {engine} reply mismatch: {raw[:400]}")
    return {k: elapsed[k] for k in ("wall", "cpu", "wait")}


def peak(proc):
    lines = Path(f"/proc/{proc.pid}/status").read_text().splitlines()
    return next(int(line.split()[1]) for line in lines if line.startswith("VmHWM:"))


def session(tool, work, mode, steps, record, write):
    engine = "orc" if mode == "orc" else "interpreter"
    start = perf_counter_ns()
    with child(work.path, tool, int("fault" in steps)) as proc:
        launch = perf_counter_ns() - start
        for step in steps:
            if step == "fault":
                raw, elapsed = exchange(proc, encoded(work.bad | dict(engine=engine)), False)
                work.verify_fault(json.loads(raw))
                time = {k: elapsed[k] for k in ("wall", "cpu", "wait")}
            else:
                time = checked(proc, work, engine, "reuse" if step == "repair" else step)
            write(dict(**record, step=step, launch=launch if step == "source" else 0,
                       **time, peak_kib=peak(proc)))


def kernel(programs, work, mode, record, write):
    kernel = programs / ("plain" if mode == "plain" else "jit") / "kernel"
    engine = "orc" if mode == "orc" else "interpreter"
    proc = subprocess.run([kernel, "case.json", "long", engine], cwd=work.path, check=True,
                          stdout=subprocess.PIPE, timeout=90)
    data = json.loads(proc.stdout)
    require(data.pop("engine") == engine and data.pop("events") == (work.name == "cdc")
            and data.pop("samples") == LENGTHS["long"], "kernel workload")
    write(record | data)


def cumulative(tools, work, window, write, full):
    """Compare whole sequences, including the actual cold start of every process."""
    modes = ("plain", "interpreter", "orc")
    totals = dict.fromkeys(modes, 0)
    with ExitStack() as stack:
        clients = {}
        for mode in (modes if window == 1 else reversed(modes)):
            start = perf_counter_ns()
            clients[mode] = stack.enter_context(child(work.path, tools[mode], 0))
            launch = perf_counter_ns() - start
            for step in ("source", "first"):
                proc = clients[mode]
                time = checked(proc, work, "orc" if mode == "orc" else "interpreter", step)
                totals[mode] += launch + time["wall"]
                write(dict(window=window, case=work.name, round=0, mode=mode,
                           step=step, launch=launch, peak_kib=peak(proc), **time))
                launch = 0
        wins = 0
        for i in range(1, (128 if full else 2) + 1):
            offset = (i + window) % len(modes)
            for mode in modes[offset:] + modes[:offset]:
                proc = clients[mode]
                time = checked(proc, work, "orc" if mode == "orc" else "interpreter", "long")
                totals[mode] += time["wall"]
                write(dict(window=window, case=work.name, round=i, mode=mode,
                           step="long", launch=0, peak_kib=peak(proc), **time))
            wins = wins + 1 if totals["orc"] < min(totals["plain"], totals["interpreter"]) else 0
            if wins == 3:
                break


def writer(stack, out, name, fields):
    f = stack.enter_context((out / name).open("w", newline=""))
    table = csv.DictWriter(f, fields, lineterminator="\n")
    table.writeheader()
    return table.writerow


def cpu_state(cpu):
    siblings = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology/thread_siblings_list").read_text().strip()
    wanted = {"cpu" + x for x in siblings.split(",")}
    return {p[0]: list(map(int, p[1:9]))
            for p in map(str.split, Path("/proc/stat").read_text().splitlines()) if p[0] in wanted}


def swap_lanes(tool, work):
    # Change the operand, not the expected data, then restore the original source.
    src = work.path / "history.xum"
    old = src.read_text()
    new = old.replace("bit_at(data, lane)", "bit_at(data, W - 1 - lane)")
    require(new != old, "missing edit target")
    try:
        src.write_text(new)
        req = work.calls["interpreter"]["block"][0]
        proc = subprocess.run([tool, "--session-v1"], cwd=work.path, input=req, capture_output=True,
                              timeout=15)
        diag = json.loads(proc.stdout)["diagnostic"]
        require(proc.returncode == 1 and diag["code"] == "E_MISMATCH"
                and diag["event"]["index"] == 33 and diag["event"]["actual"] == (1 << 31)
                and diag["event"]["expected"] == 1, "lane reversal escaped")
        return diag
    finally:
        src.write_text(old)


def run(args):
    cpus = sorted(os.sched_getaffinity(0))
    full = args.command == "measure"
    require(not full or len(cpus) == 1, "fix a single CPU for formal timing")
    out = args.out
    programs = args.build.resolve()
    out.mkdir(parents=True)
    with TemporaryDirectory() as tmp, ExitStack() as stack:
        root = Path(tmp)
        binaries = {"old": args.old, "plain": programs / "plain/xumi",
                    "interpreter": programs / "jit/xumi", "orc": programs / "jit/xumi"}
        tools = {}
        for name, source in binaries.items():
            target = root / name.ljust(12, "_")
            copyfile(source, target)
            target.chmod(0o755)
            tools[name] = target
        jobs = {name: Workload(root / name, name) for name in CASES}
        metadata = dict(command=args.command, cpus=cpus, python=platform.python_version(),
                        kernel=platform.release(), revision=(programs / "revision").read_text().strip(),
                        sizes={k: v.stat().st_size for k, v in tools.items()},
                        rejected=controls(tools["plain"], tools["orc"]),
                        reversal=swap_lanes(tools["plain"], jobs["history"]), windows=[])
        v1 = writer(stack, out, "v1.csv", V1)
        pure = writer(stack, out, "kernel.csv", KERNEL)
        cumulative_row = writer(stack, out, "cumulative.csv", V1)
        for window in (1, 2) if full else (1,):
            stats = dict(start=time_ns(), start_load=os.getloadavg(), start_cpu=cpu_state(cpus[0]))
            for number, name, mode in schedule(full):
                if number in (1, 13, 102) and name == CASES[0]:
                    print("window", window, number, mode, flush=True)
                record = dict(window=window, case=name, round=number, mode=mode)
                session(tools[mode], jobs[name], mode, sequence(number, name), record, v1)
                if number <= 12 and mode != "old":
                    kernel(programs, jobs[name], mode, record, pure)
            cumulative(tools, jobs["history"], window, cumulative_row, full)
            stats.update(end=time_ns(), end_load=os.getloadavg(), end_cpu=cpu_state(cpus[0]))
            metadata["windows"].append(stats)
        (out / "run.json").write_bytes(encode(metadata))
    (out / "summary.json").write_bytes(encode(audit(out)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "measure"):
        cli = commands.add_parser(name)
        cli.add_argument("old", type=Path)
        cli.add_argument("build", type=Path)
        cli.add_argument("out", type=Path)
    commands.add_parser("report").add_argument("out", type=Path)
    args = parser.parse_args()
    if args.command == "report":
        stats = audit(args.out)
        require(stats == json.loads((args.out / "summary.json").read_text()), "summary mismatch")
        print(json.dumps(stats["intervals"]))
    else:
        run(args)


if __name__ == "__main__":
    main()
