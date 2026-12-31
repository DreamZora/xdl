"""Time saving, reporting and repairing the same output edit in three variants."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import select
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.stage78lang.replay import require
from experiments.stage87startup.__main__ import ready
from experiments.stage92.integration.measure import session
from experiments.stage107.__main__ import expected, write_rows
from .workload import quota, sensor

HERE = Path(__file__).resolve().parent
PHASES = ("fresh", "first", "repeat", "error", "repair")
ARMS = ("manual", "repeat_manual", "one", "both")


def checked(proc, phase, packet, trace, top, source, changed, start):
    proc.stdin.write(packet)
    proc.stdin.flush()
    if not select.select([proc.stdout], [], [], 10)[0]:
        raise TimeoutError("missing reply")
    got = json.loads(proc.stdout.readline())
    if phase == "error":
        diag = got["diagnostic"]
        pos = diag["primary"]
        line = changed.splitlines()[pos["line"]-1]
        require(diag["code"] == "E_NAME" and diag["instance"] == top and
                line[pos["column"]-1:pos["end_column"]-1] == "missing", diag)
    else:
        require(got["ok"] and not got["artifacts"] and got["trace"] == trace, (top, phase))
        total = 1 + source.count("inst ")
        want = {"repeat": 0, "repair": 1}.get(phase, total)
        require(len(got["rebuilt"]) == want and len(got["reused"]) == total-want, got.keys())
        require(got["plan_reused"] == (phase == "repeat"), phase)
        if phase == "repair":
            require(got["rebuilt"] == [top], top)
    return perf_counter_ns() - start


def measure(work, exe, top, direct):
    if top == "quota":
        paths, rows, assignment = ("manual", "manual", "partial", ""), quota(3, 4)[2], "used = count"
    else:
        paths = ("sensors/plain", "sensors/plain", "sensors/tree", "sensors")
        rows, assignment = sensor(4)[2], "reading = held"
    arms = ("files", "repeat_files", "library") if direct else ARMS
    if direct:
        paths = [paths[-1]]*len(arms)
    pin = assignment.split()[0]
    files, sources, packets = {}, {}, {}
    for label, folder in zip(arms, paths, strict=True):
        path = work / label / (top+".xum")
        path.parent.mkdir()
        sources[label] = (HERE / folder / path.name).read_text()
        req = dict(version=1, top=top+".xum", emit=[], sim="sim.jsonl")
        if label.endswith("files"):
            req["libs"] = [str(HERE/"lib"/"trial"/(k+".xum")) for k in ("sum_tree", "sat_add")]
            sources[label] = sources[label].replace("import trial.numeric", "").replace("numeric.", "")
        else:
            req["library_roots"] = [str(HERE/"lib")]
        packets[label] = (json.dumps(req) + "\n").encode()
        path.write_text(sources[label])
        write_rows(path.parent, rows[:96], "sim.jsonl")
        files[label] = path
    trace = expected(rows[:96])
    samples = {label: {phase: [] for phase in PHASES} for label in arms}
    result = dict(affinity=sorted(os.sched_getaffinity(0)), samples_ns=samples,
                  peak_kib={}, load_1m=[os.getloadavg()[0]])
    with ExitStack() as stack:
        warm = {k: stack.enter_context(session(p.parent, exe, faults=True)) for k, p in files.items()}
        for k in arms:
            checked(warm[k], "fresh", packets[k], trace, top, sources[k], None, perf_counter_ns())
        for i in range(101):
            for j, phase in enumerate(PHASES):
                offset = (i+j) % len(arms)
                for label in arms[offset:] + arms[:offset]:
                    f, src, packet = files[label], sources[label], packets[label]
                    if phase in ("fresh", "first"):
                        start = perf_counter_ns()
                        with session(f.parent, exe, faults=False) as proc:
                            if phase == "first":
                                ready(proc)
                                start = perf_counter_ns()
                            elapsed = checked(proc, phase, packet, trace, top, src, None, start)
                    else:
                        changed = src.replace(assignment, pin+" = missing")
                        fixed = src.replace(assignment, assignment+" | 0") if i % 2 == 0 else src
                        start = perf_counter_ns()
                        if phase != "repeat":
                            f.write_text(changed if phase == "error" else fixed)
                        elapsed = checked(warm[label], phase, packet, trace, top, src, changed, start)
                    samples[label][phase].append(elapsed)
        for k, proc in warm.items():
            status = Path(f"/proc/{proc.pid}/status").read_text().splitlines()
            result["peak_kib"][k] = int(next(s for s in status if s.startswith("VmHWM:")).split()[1])
    result["load_1m"].append(os.getloadavg()[0])
    return result


def summary(data):
    for top, case in data.items():
        print(top, "affinity", case["affinity"], "load", case["load_1m"])
        for label, phases in case["samples_ns"].items():
            summary = {}
            for phase in PHASES:
                values = phases[phase]
                require(len(values) == 101 and min(values) > 0, phase)
                summary[phase] = tuple(round(v/1e6, 3) for v in (median(values), sorted(values)[95]))
            print(label, summary, case["peak_kib"][label])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--direct", action="store_true", help="hold module hierarchy fixed")
    args = parser.parse_args()
    results = {}
    for top in ("quota", "calibrate"):
        with TemporaryDirectory() as tmp:
            results[top] = measure(Path(tmp), args.compiler.resolve(strict=True), top, args.direct)
    args.out.write_text(json.dumps(results, separators=(",", ":"))+"\n")
    summary(results)
