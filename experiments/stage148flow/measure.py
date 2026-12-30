"""Alternate two signed widths and include the full pre/post output comparison."""
import argparse
from contextlib import ExitStack
import csv
import json
import os
from pathlib import Path
from subprocess import PIPE, Popen
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.rtl_map.audit import require
from experiments.stage7d.interactive import percentiles
from experiments.stage107.__main__ import expected, write_rows
from .traffic import exercise

HERE = Path(__file__).resolve().parent
ARMS = ("packed", "typed")


def measure(work, exe):
    jobs, answers = {}, {}
    for w in (6, 9):
        params = dict(A=3, B=2, W=w)
        _, rows, _ = exercise("samples", **params)
        vectors = f"w{w}.jsonl"
        write_rows(work, rows, vectors)
        answers[w] = expected(rows)
        for arm in ARMS:
            packed = arm == "packed"
            top = (HERE / "plain" if packed else HERE) / "samples.xdl"
            request = dict(version=1, top=str(top), params=params, sim=vectors,
                           libs=[str(HERE / "bit_buffer.xdl")] if packed else [],
                           library_roots=[] if packed else [str(HERE / "lib")])
            jobs[arm, w, True] = (json.dumps(request) + "\n").encode()
            del request["sim"]
            jobs[arm, w, False] = (json.dumps(request) + "\n").encode()

    measurements = []

    def launch():
        return Popen([exe, "--session-v1"], cwd=work, stdin=PIPE, stdout=PIPE)

    def check(process, arm, width, start, mode):
        replay = not mode.startswith("compile")
        process.stdin.write(jobs[arm, width, replay])
        process.stdin.flush()
        answer = json.loads(process.stdout.readline())
        require(answer["ok"], answer.get("diagnostic"))
        if replay:
            require(answer["trace"] == answers[width], (mode, arm, width))
        elapsed = perf_counter_ns() - start
        hit = mode == "reuse"
        require(len(answer["rebuilt"]) == (0 if hit else 2) and
                answer.get("plan_reused", False) == hit, answer.keys())
        status = Path(f"/proc/{process.pid}/status").read_text().splitlines()
        peak = next(line.split()[1] for line in status if line.startswith("VmHWM:"))
        measurements.append(dict(mode=mode, arm=arm, W=width, ns=elapsed, peak_kib=int(peak)))

    with ExitStack() as stack:
        servers = {}
        checks = {}
        for arm in ARMS:
            start = perf_counter_ns()
            servers[arm] = stack.enter_context(launch())
            check(servers[arm], arm, 9, start, "first")
            checks[arm] = stack.enter_context(launch())
            check(checks[arm], arm, 9, perf_counter_ns(), "compile_first")
        for i in range(101):
            width = 6 if i % 2 == 0 else 9
            order = ARMS if i % 4 in (0, 3) else ARMS[::-1]
            for arm in order:
                start = perf_counter_ns()
                with launch() as cold:
                    check(cold, arm, width, start, "cold")
                require(cold.returncode == 0, arm)
            for arm in reversed(order):
                check(servers[arm], arm, width, perf_counter_ns(), "edit")
            for arm in order:
                check(servers[arm], arm, width, perf_counter_ns(), "reuse")
            for arm in reversed(order):
                check(checks[arm], arm, width, perf_counter_ns(), "compile")
        for server in (*servers.values(), *checks.values()):
            server.stdin.close()
            require(server.wait(timeout=10) == 0, "bad session")
    return measurements


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    print("cpu", sorted(os.sched_getaffinity(0)), "initial load", os.getloadavg()[0])
    with TemporaryDirectory() as sandbox:
        rows = measure(Path(sandbox), args.compiler.resolve(strict=True))
    with args.out.open("x") as dst:
        writer = csv.DictWriter(dst, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print("final load", os.getloadavg()[0])
    for mode in ("first", "cold", "edit", "reuse", "compile"):
        for arm in ARMS:
            group = [row for row in rows if row["mode"] == mode and row["arm"] == arm]
            print(mode, arm, "P50/P95 ms", *(round(n/1e6, 4) for n in
                  percentiles([row["ns"] for row in group])), "peak KiB", max(row["peak_kib"] for row in group))
