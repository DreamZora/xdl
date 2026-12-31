"""Alternate two- and three-item packets; stop timing after checking every event."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.rtl_map.audit import require
from experiments.stage7d.interactive import percentiles
from experiments.stage107.__main__ import write_rows
from .traffic import calendar

HERE = Path(__file__).resolve().parent
ARMS = ("plain", "trial")


def measure(work, compiler):
    requests, expected = {}, {}
    for n in (2, 3):
        _, events, _ = calendar("packets", n, 4)
        rows = events[:240]
        name = f"n{n}.jsonl"
        write_rows(work, (dict(inputs=i, expect=o) for i, o in rows), name)
        expected[n] = [dict(event=i, after=o) for i, (_, o) in enumerate(rows, 1)]
        expected[n].append(dict(checked=240, engine="interpreter", events=240, status="ok"))
        for arm in ARMS:
            src = HERE / "plain" if arm == "plain" else HERE
            request = dict(version=1, top=str(HERE / "packets.xum"), libs=[str(src / "transport.xum")],
                           library_roots=[str(HERE / "lib")] if arm == "trial" else [],
                           params=dict(N=n), events=name, emit=[])
            requests[arm, n] = (json.dumps(request) + "\n").encode()

    def start():
        return subprocess.Popen([compiler, "--session-v1"], cwd=work,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def exchange(proc, arm, n, begin):
        proc.stdin.write(requests[arm, n])
        proc.stdin.flush()
        result = json.loads(proc.stdout.readline())
        require(result["ok"] and result["trace"] == expected[n], result.get("diagnostic"))
        elapsed = perf_counter_ns() - begin
        require(len(result["rebuilt"]) == (2 if arm == "plain" else 5)
                and not result["plan_reused"] and not result["reused"], result.keys())
        return elapsed

    first, peaks, live = {}, {}, {}
    samples = {mode: {arm: [] for arm in ARMS} for mode in ("fresh", "resident")}
    load = [os.getloadavg()[0]]
    with ExitStack() as stack:
        for arm in ARMS:
            begin = perf_counter_ns()
            live[arm] = stack.enter_context(start())
            first[arm] = exchange(live[arm], arm, 3, begin)
        for i in range(101):
            n = 2 + i % 2
            order = ARMS if i % 4 in (0, 3) else ARMS[::-1]
            for arm in order:
                begin = perf_counter_ns()
                with start() as proc:
                    samples["fresh"][arm].append(exchange(proc, arm, n, begin))
                require(proc.returncode == 0, proc.returncode)
            for arm in reversed(order):
                samples["resident"][arm].append(exchange(live[arm], arm, n, perf_counter_ns()))
        for arm, proc in live.items():
            status = Path(f"/proc/{proc.pid}/status").read_text().splitlines()
            peaks[arm] = int(next(line for line in status if line.startswith("VmHWM:")).split()[1])
            proc.stdin.close()
            require(proc.wait(timeout=10) == 0, "session error")
    load.append(os.getloadavg()[0])
    return dict(first_ns=first, samples_ns=samples, peak_kib=peaks, load_1m=load)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        data = measure(Path(tmp), args.compiler.resolve(strict=True))
    args.output.write_text(json.dumps(data, sort_keys=True) + "\n")
    print(data["first_ns"], data["peak_kib"], data["load_1m"])
    for mode, arms in data["samples_ns"].items():
        for arm, values in arms.items():
            print(mode, arm, "P50/P95 ms", *(n / 1e6 for n in percentiles(values)))
