"""Paired V1 turnaround and peak user-process RSS for the two held-out sources."""

import argparse
from contextlib import contextmanager
import csv
import json
from pathlib import Path
from statistics import median
from subprocess import Popen, PIPE
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.stage39c import require
from .checks import ARMS, FORMATS, HERE, MEASURE, params, trace


@contextmanager
def session(compiler, work, task):
    with Popen([compiler, "--session-v1"], cwd=work, stdin=PIPE, stdout=PIPE) as process:
        try:
            yield process
        finally:
            process.stdin.close()
            require(process.wait(timeout=10) == int(task == "error"), "V1 exit")


def rss(process):
    status = Path(f"/proc/{process.pid}/status").read_text()
    return int(status.split("VmHWM:")[1].split()[0])


def request(work, arm, index, task):
    case = MEASURE[index]
    obj = dict(version=1, top=arm+".xum", params=params(case, arm), emit=[])
    if task == "sim":
        path = work/f"{index}.jsonl"
        path.write_text("".join(json.dumps(row)+"\n" for row in case.rows))
        obj["sim"] = path.name
    elif task == "error":
        obj["params"]["SPAN"] += 1
    else:
        obj["no_source_comments"] = True
        obj["emit"] = FORMATS
    return (json.dumps(obj)+"\n").encode()


def exchange(process, data, started):
    process.stdin.write(data)
    process.stdin.flush()
    reply = json.loads(process.stdout.readline())
    elapsed = perf_counter_ns() - started
    return reply, elapsed, rss(process)


def run_pairs(compiler, work, task, writer):
    requests = {(arm, i): request(work, arm, i, task) for arm in ARMS for i in (0, 1)}
    reference = {}
    for arm in ARMS:
        (work/(arm+".xum")).write_bytes((HERE/"measured"/(arm+".xum")).read_bytes())
        for i in (0, 1):
            with session(compiler, work, task) as process:
                row, _, _ = exchange(process, requests[arm, i], perf_counter_ns())
            if task == "error":
                require(not row["ok"] and "division" in row["diagnostic"]["message"], row)
            elif task == "sim":
                require(row["trace"] == trace(MEASURE[i]), "wrong output samples")
            else:
                require(set(row["artifacts"]) == set(FORMATS), "missing format")
            reference[arm, i] = row

    if task == "emit":
        for i in (0, 1):
            require(reference["explicit", i]["artifacts"] == reference["direct", i]["artifacts"],
                    "different generated logic")

    with session(compiler, work, task) as left, session(compiler, work, task) as right:
        warm = dict(zip(ARMS, (left, right), strict=True))
        for arm, process in warm.items():
            exchange(process, requests[arm, 1], perf_counter_ns())
        for index in range(101):
            i = index % 2
            order = ARMS if index % 4 in (0, 3) else ARMS[::-1]
            for mode in ("cold", "warm"):
                for arm in order:
                    data = requests[arm, i]
                    started = perf_counter_ns()
                    if mode == "cold":
                        with session(compiler, work, task) as process:
                            row, ns, peak = exchange(process, data, started)
                    else:
                        row, ns, peak = exchange(warm[arm], data, started)
                    require(row == reference[arm, i], f"{task} {mode} {index} {arm}")
                    writer.writerow((task, mode, index, arm, ns, peak))


def summarize(path):
    with path.open() as f:
        rows = list(csv.DictReader(f))
    for task in ("emit", "sim", "error"):
        for mode in ("cold", "warm"):
            for arm in ARMS:
                subset = [r for r in rows if (r["task"], r["mode"], r["arm"]) == (task, mode, arm)]
                require(len(subset) == 101, "missing pairs")
                times = sorted(int(r["ns"]) for r in subset)
                mad = median(abs(x-median(times)) for x in times)
                peak = max(int(r["peak_kib"]) for r in subset)
                print(task, mode, arm, f"p50={times[50]/1e6:.4f} p95={times[95]/1e6:.4f} ms",
                      f"MAD={mad/1e6:.4f} ms peak={peak} KiB")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--compiler", type=Path, help="Run measurements into a new CSV")
    args = parser.parse_args()
    if args.compiler:
        with TemporaryDirectory() as root, args.csv.open("x") as output:
            writer = csv.writer(output, lineterminator="\n")
            writer.writerow(("task", "mode", "index", "arm", "ns", "peak_kib"))
            for task in ("emit", "sim", "error"):
                run_pairs(args.compiler.resolve(strict=True), Path(root), task, writer)
    summarize(args.csv)


if __name__ == "__main__":
    main()
