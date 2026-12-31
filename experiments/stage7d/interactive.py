"""Time one request at a time on --sim -, keeping stdin open through each response."""

import argparse
import csv
from dataclasses import dataclass
from hashlib import sha256
from itertools import islice
import json
import os
from pathlib import Path
import platform
import re
import signal
from statistics import median
import subprocess
from time import perf_counter_ns

from ..orc.measure import encoded
from ..stage7c.oracle import EXAMPLES
from .cases import Case, vectors, workloads
from .measure import compare, digest
from .sampling import sources

TIMES = ("first_ns", "next_ns", "cold_fault_ns", "warm_fault_ns")
BUILDS = ("baseline", "candidate")
FIELDS = ("case", "round", "first", "build", *TIMES)
ROUNDS = 101


@dataclass(frozen=True)
class Stream:
    case: Case
    normal: list[tuple[bytes, bytes]]
    failure: list[tuple[bytes, bytes]]


def stream(case, rows, sample, phase, pin, location):
    """Flip just one checked bit; the correct prefix remains observable."""
    normal = []
    for i, (pins, before, after) in enumerate(rows, 1):
        row = dict(inputs=pins, expect=after)
        if before is not None:
            row["before"] = before
        normal.append((encoded(row), encoded(dict(sample=i, before=before, after=after))))
    failure = normal[:sample-1]
    bad = json.loads(normal[sample-1][0])
    values = bad["expect" if phase == "after" else "before"]
    actual = values[pin]
    values[pin] ^= 1
    line, col, end = location
    inputs = encoded(bad["inputs"]).decode().strip()
    params = json.dumps(case.params, sort_keys=True)
    message = (f"{case.sources[0]}:{line}:{col}: E_MISMATCH: sample {sample} phase={phase} "
               f"signal={pin} expected={values[pin]} actual={actual} inputs={inputs} "
               f"in {case.top} {params} (end column {end})\n")
    failure.append((encoded(bad), message.encode()))
    return Stream(case, normal, failure)


def streams():
    blink = Case("blink", "Blink", (EXAMPLES / "blink/next.xum",),
                 dict(CLK_HZ=18, BLINK_HZ=3), dict(rst=1), dict(led=1))
    short = (EXAMPLES / "blink/short.jsonl").read_text().splitlines()
    rows = ((r["inputs"], r.get("before"), r["expect"]) for r in map(json.loads, short))
    extended = {c.name: c for c in workloads("extended")}
    pipe, rr = extended["pipe"], extended["round_robin"]
    return [
        stream(blink, rows, 4, "after", "led", (13, 21, 24)),
        stream(pipe, islice(vectors(pipe), 17), 6, "before", "ready_in", (8, 28, 36)),
        stream(rr, islice(vectors(rr), 35), 9, "after", "source_b", (23, 32, 40)),
    ]


def exchange(cmd, rows, fault, timeout=5):
    """Return cold first/reply #2 or cold/warm first fault, including verification."""
    def expired(*_):
        raise TimeoutError(f"no complete interactive exchange in {timeout}s: {cmd}")

    start = perf_counter_ns()
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as p:
        # Bound the entire exchange, including partial lines and a missing final exit.
        previous = signal.signal(signal.SIGALRM, expired)
        signal.setitimer(signal.ITIMER_REAL, timeout)
        try:
            for i, (request, reply) in enumerate(rows, 1):
                channel = p.stderr if fault and i == len(rows) else p.stdout
                sent = perf_counter_ns()
                p.stdin.write(request)
                p.stdin.flush()
                compare(channel.readline(len(reply)+1), reply)
                received = perf_counter_ns()
                if i == 1:
                    first = received - start
                elif i == 2:
                    second = received - sent
            if not fault:
                p.stdin.close()
                end = encoded(dict(engine="interpreter", checked=len(rows),
                                   samples=len(rows), status="ok"))
                compare(p.stdout.readline(len(end)+1), end)
            # On a fault the compiler must exit without waiting for EOF.
            if p.wait() != int(fault) or p.stdout.read(1) or p.stderr.read(1):
                raise ValueError(f"unexpected exit or trailing output: {cmd}, status {p.returncode}")
            return (received - start, received - sent) if fault else (first, second)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)
            if p.poll() is None:
                p.kill()


def inputs(tests, *, source=Path):
    cases = {}
    for t in tests:
        marker = t.failure[-1][1].decode().removeprefix(str(t.case.sources[0].parent) + "/")
        cases[t.case.name] = dict(params=t.case.params, samples=len(t.normal), fault=marker.strip(),
                                  fault_sample=len(t.failure),
                                  checked_sha256=sha256(b"".join(r for r, _ in t.normal)).hexdigest())
    return dict(cases=cases, sources=sources((t.case for t in tests), source=source))


def metadata(builds, tests, rounds):
    return dict(rounds=rounds, cpus=sorted(os.sched_getaffinity(0)), python=platform.python_version(),
                kernel=platform.release(), **inputs(tests),
                **{name: digest(p) for name, p in builds.items()})


def percentiles(values):
    ordered = sorted(values)
    return median(ordered), ordered[(95 * len(values) - 1) // 100]


def schedule(tests, rounds):
    for i, test in enumerate(tests):
        for r in range(rounds):
            order = BUILDS if (i+r) % 2 == 0 else BUILDS[::-1]
            for name in order:
                yield test, [test.case.name, str(r+1), order[0], name]


def summarize(path, *, source=Path):
    tests = streams()
    meta = json.loads(path.with_suffix(".json").read_text())
    rounds = meta["rounds"]
    if (not isinstance(rounds, int) or rounds < ROUNDS or meta["csv_sha256"] != digest(path)
            or any(not re.fullmatch("[0-9a-f]{64}", meta[name]) for name in BUILDS)
            or any(meta[key] != expected for key, expected in inputs(tests, source=source).items())):
        raise ValueError("incomplete rounds or changed interactive inputs, binaries or CSV")
    rows = {(t.case.name, name): [] for t in tests for name in BUILDS}
    with path.open() as f:
        reader = csv.reader(f)
        if tuple(next(reader, [])) != FIELDS:
            raise ValueError("wrong interactive columns")
        for (_, key), row in zip(schedule(tests, rounds), reader, strict=True):
            if row[:4] != key or len(row) != len(FIELDS) or min(map(int, row[4:])) <= 0:
                raise ValueError(f"missing, out-of-order or invalid interactive data for {key}")
            rows[key[0], key[3]].append(tuple(map(int, row[4:])))
    print("| 负载 | 指标 | 旧版 P50 / P95 µs | 新版 P50 / P95 µs | 旧版波动带 | P95 变化 | 超限 |")
    print("| --- | --- | ---: | ---: | ---: | ---: | --- |")
    for t in tests:
        case = t.case.name
        columns = [zip(*rows[case, b]) for b in BUILDS]
        labels = ["启动至首条", "第二条", "启动至首错", "故障输入至首错"]
        for label, old, new in zip(labels, *columns, strict=True):
            a, b = percentiles(old)
            c, d = percentiles(new)
            noise = 3 * median(abs(x - a) for x in old) / a
            change = d / b - 1
            over = "是" if d > b * (1 + max(0.05, noise)) else "否"
            print(f"| {case} | {label} | {a/1000:.3f} / {b/1000:.3f} | "
                  f"{c/1000:.3f} / {d/1000:.3f} | {noise:.1%} | {change:+.1%} | {over} |")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in (*BUILDS, "csv", "summary"):
        cli.add_argument("--" + arg, type=Path)
    cli.add_argument("--rounds", type=int, default=ROUNDS)
    args = cli.parse_args()
    if args.summary:
        if args.baseline or args.candidate or args.csv or args.rounds != ROUNDS:
            cli.error("--summary takes only the CSV path")
        return summarize(args.summary)
    if not (args.baseline and args.candidate and args.csv and args.csv.suffix == ".csv"):
        cli.error("provide --baseline, --candidate and --csv FILE.csv")
    if args.rounds < 1:
        cli.error("positive rounds required")
    builds = {k: getattr(args, k).resolve(strict=True) for k in BUILDS}
    tests = streams()
    meta = metadata(builds, tests, args.rounds)
    with args.csv.open("w", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(FIELDS)
        for test, key in schedule(tests, args.rounds):
            cmd = test.case.args(builds[key[-1]]) + ["--sim", "-"]
            writer.writerow((*key, *exchange(cmd, test.normal, False),
                             *exchange(cmd, test.failure, True)))
    if metadata(builds, streams(), args.rounds) != meta:
        raise ValueError("source, reference or build changed during measurement")
    meta["csv_sha256"] = digest(args.csv)
    args.csv.with_suffix(".json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")
    if args.rounds >= ROUNDS:
        summarize(args.csv)
    else:
        print(f"{args.rounds} smoke rounds matched, formal report requires at least {ROUNDS}")


if __name__ == "__main__":
    main()
