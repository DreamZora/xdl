"""Edit-to-checked-frame latency and 256-frame throughput for the same pin traces."""
import argparse
import csv
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from random import Random
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from . import rtl
from .frozen import FIFO, TOP
from .oracle import DIVISORS, schedule, shorten
from .runner import TARGETS, check, command, trace, validate_inputs, vectors

TASKS = ("first", "fault", "burst")


def workload(task, div):
    case = schedule(task, div)
    if task == "fault":
        # Stop both engines on the exact failing edge. The full negative
        # regression separately verifies the compiler's own diagnostic.
        n = 2 + 10 * div
        case = replace(case, inputs=case.inputs[:n], expected=case.expected[:n])
    return case


def execute(work, args, timer):
    proc = subprocess.run([*timer, *args], cwd=work, check=True, timeout=30,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if proc.stderr:
        raise ValueError(f"{args[0]}: {proc.stderr[:300]}")
    return proc.stdout


def trial(work, cmd, source, case, target, *, peak=False):
    """A new CLI for every edit. Only the source save and run are timed."""
    rss = work / "rss"
    timer = []
    if peak:
        rss.write_text("")
        timer = ["/usr/bin/time", "-a", "-o", rss, "-f", "%M"]
    start = perf_counter_ns()
    (work / "UartTx.xdl").write_text(source)
    if target == "interpreter":
        text = execute(work, [*cmd, "--sim", "inputs.jsonl"], timer)
    else:
        dut = f"dut.{target}"
        language = {"sv": "-g2012", "v": "-g2001"}[target]
        execute(work, [*cmd, "--emit", target, "-o", dut], timer)
        execute(work, ["iverilog", language, "-tnull", dut], timer)
        execute(work, ["iverilog", "-g2012", "-s", "tb", "-o", "sim", dut, "tb.sv"], timer)
        text = execute(work, ["vvp", "sim"], timer)
    received = perf_counter_ns()
    parse = trace if target == "interpreter" else rtl.parse_trace
    rows = parse(text, len(case.inputs))
    check(case, rows)
    end = perf_counter_ns()
    if peak:
        values = [int(v) for v in rss.read_text().splitlines()]
        if len(values) != (1 if target == "interpreter" else 4) or min(values) <= 0:
            raise ValueError(f"invalid process peaks: {values}")
        return max(values)
    return dict(tool_ns=received-start, verify_ns=end-received, total_ns=end-start)


def measure(binary, rounds, bursts):
    if min(rounds, bursts) < 1:
        raise ValueError("round counts must be positive")
    validate_inputs()
    rng = Random(7)
    digest = sha256(binary.read_bytes()).hexdigest()
    jobs = [(task, div) for task in TASKS for div in DIVISORS]
    with TemporaryDirectory() as directory:
        work = Path(directory)
        (work / "Fifo2.xdl").write_text(FIFO.read_text())
        for task, div in jobs:
            case = workload(task, div)
            source = TOP.read_text()
            if task == "fault":
                source = shorten(source)
            cmd = command(binary, div)
            rtl.prepare(work, case.inputs)
            (work / "inputs.jsonl").write_text(vectors(case))
            count = bursts if task == "burst" else rounds
            for number in range(1, count+1):
                order = rng.sample(TARGETS, len(TARGETS))
                times = {t: trial(work, cmd, source, case, t) for t in order}
                # Repeat separately so GNU time startup is never part of latency.
                peaks = {}
                if number <= bursts:
                    for t in reversed(order):
                        peaks[t] = trial(work, cmd, source, case, t, peak=True)
                for position, t in enumerate(order, 1):
                    yield dict(task=task, div=div, round=number, position=position,
                               target=t, samples=len(case.inputs), **times[t],
                               peak_kib=peaks.get(t, ""), sha256=digest)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--rounds", type=int, default=101)
    cli.add_argument("--bursts", type=int, default=7)
    cli.add_argument("--csv", type=Path, required=True)
    args = cli.parse_args()
    if args.csv.exists() and args.csv.samefile(args.compiler):
        cli.error("output would overwrite compiler")
    rows = list(measure(args.compiler.resolve(), args.rounds, args.bursts))
    with args.csv.open("w", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} verified trials, {sum(bool(r['peak_kib']) for r in rows)} RSS probes")


if __name__ == "__main__":
    main()
