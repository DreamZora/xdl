"""Interleave checked cold CLI runs with cold and warm V1 requests on one CPU."""
import argparse
import json
import os
from pathlib import Path
import platform
from resource import getrusage, RUSAGE_CHILDREN
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..stage7d.engine_errors import complete, lines, observations
from ..stage72 import require
from ..stage74 import encoded
from ..stage87counter.__main__ import child, exchange
from ..stage111.__main__ import peak
from . import CASES, ENGINES, prepare, request, success
from .oracle import rows

COUNT = 4096
ROUNDS = 12


def fixtures(root, case):
    vectors = rows(case, COUNT)
    name = f"{case}.jsonl"
    (root / name).write_bytes(lines(vectors))
    jobs = {}
    for engine in ENGINES:
        req = request(case, engine, name)
        for phase in ("first", "hot"):
            # V1 serializes the trace separately, after the other keys.
            item = success(case, engine, vectors, phase == "hot")
            trace = item.pop("trace")
            want = encoded(item)[:-2] + b',"trace":' + encoded(trace)[:-1] + b'}\n'
            jobs[engine, phase] = encoded(req), want
        command = [req["top"], "--engine", engine, "--sim", name, "--batch-size", "257"]
        for key, path in req["images"].items():
            command += ["--image", f"{key}={path}"]
        jobs[engine, "cli"] = command, complete(observations(vectors), engine, "sim")
    return jobs


def cpu_ns():
    r = getrusage(RUSAGE_CHILDREN)
    return round(1e9 * (r.ru_utime + r.ru_stime))


def sample(root, exe, engine, jobs):
    args, expected = jobs[engine, "cli"]
    cpu = cpu_ns()
    start = perf_counter_ns()
    run = subprocess.run([exe, *args], cwd=root, timeout=60, capture_output=True, check=True)
    stats = dict(cli=dict(wall=perf_counter_ns() - start, cpu=cpu_ns() - cpu))
    require(run.stdout == expected and not run.stderr, (args, run.stderr[:256]))

    start = perf_counter_ns()
    with child(root, exe, 0) as proc:
        stats["launch"] = perf_counter_ns() - start
        for phase in ("first", "hot"):
            data, expected = jobs[engine, phase]
            actual, stats[phase] = exchange(proc, data, False)
            require(actual == expected, (engine, phase, actual[:200]))
        stats["peak_kib"] = peak(proc)
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    cpus = os.sched_getaffinity(0)
    require(len(cpus) == 1, "select one free logical core using taskset -c")
    cpu = next(iter(cpus))
    processor = next(s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
                     if s.startswith("model name"))
    data = dict(cpu=cpu, processor=processor, kernel=platform.release(), python=platform.python_version(),
                compiler_bytes=exe.stat().st_size, samples=COUNT, rounds=ROUNDS, windows=[])
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        prepare(root)
        cases = {case: fixtures(root, case) for case in CASES}
        for window in range(2):
            results = []
            for i in range(ROUNDS):
                for case in CASES if not window else reversed(CASES):
                    for engine in ENGINES if (window + i) % 2 == 0 else reversed(ENGINES):
                        times = sample(root, exe, engine, cases[case])
                        results.append(dict(case=case, engine=engine, round=i + 1, **times))
            data["windows"].append(results)
            for case in CASES:
                for engine in ENGINES:
                    series = [r for r in results if r["engine"] == engine and r["case"] == case]
                    ms = {p: round(median(r[p]["wall"] for r in series) / 1e6, 3)
                          for p in ("cli", "first", "hot")}
                    print(window + 1, case, engine, "median ms", ms)
    with args.out.open("x") as stream:
        json.dump(data, stream, indent=2)
        stream.write("\n")


if __name__ == "__main__":
    main()
