"""Time two ordered comparisons. Each row includes all requested output and the current RSS peak."""
import argparse
from itertools import permutations
import json
import os
from pathlib import Path
from select import select
from shutil import copyfile
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ...conv.edits.session import memory_kib
from ...stage7d.long_session import apply, encode
from ...stage78lang import require
from ...stage87counter.__main__ import child, stats
from ...stage93.increment.replay import check_reuse, check_trace, inputs
from . import cases

ROLES = ("base", "control", "test")
COMPARISONS = ("compiler", "syntax")
ORDERS = tuple(permutations(ROLES)) * 17
METRICS = ("elapsed_ns", "cpu_ns", "peak_kib")


def packets(modern):
    for step in cases(modern):
        files, msg = inputs(step, [])
        yield dict(step, emit=[]), files, (encode(msg)+"\n").encode()


def sequence(work, exe, frames, reference):
    out = {}
    # Exclude disk edits and oracle comparison; include launch in the first response.
    previous = frames[0][1]
    apply(work, {}, previous)
    opened = perf_counter_ns()
    with child(work, exe, 1) as proc:
        for index, (step, files, packet) in enumerate(frames):
            if index:
                apply(work, previous, files)
                cpu, _ = stats(proc.pid)
                start = perf_counter_ns()
            else:
                cpu, start = 0, opened
            previous = files
            proc.stdin.write(packet)
            proc.stdin.flush()
            require(select([proc.stdout], [], [], 10)[0], "V1 timed out")
            line = proc.stdout.readline()
            wall = perf_counter_ns() - start
            cpu2, _ = stats(proc.pid)
            name = step["name"]
            out[name] = [wall, cpu2-cpu, memory_kib(proc)["peak"]]
            reply = json.loads(line)
            check_trace(step, reply)
            expected = reference[name]
            if reply["ok"]:
                rebuilt = expected["rebuilt"]
                check_reuse(reply, rebuilt, rebuilt + expected["reused"])
            else:
                require(reply["diagnostic"] == expected["diagnostic"], reply)
    return out


def measure(base, candidate, reference, runs):
    samples = {}
    for group in COMPARISONS:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            jobs = {}
            for i, role in enumerate(ROLES):
                modern = group == "syntax" and role == "test"
                program = base if group == "compiler" and role != "test" else candidate
                exe = copyfile(program, root / f"xdl{i}")
                exe.chmod(0o755)
                work = root / str(i)
                work.mkdir()
                jobs[role] = (work, exe, list(packets(modern)), reference["direct" if modern else "original"])
            samples[group] = []
            for order in ORDERS[:runs]:
                samples[group].append({role: sequence(*jobs[role]) for role in order})
    return samples


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("base", type=Path)
    p.add_argument("candidate", type=Path)
    p.add_argument("reference", type=Path)
    p.add_argument("--pilot", action="store_true", help="check the six orders, not a measurement")
    args = p.parse_args()
    info = dict(cpu=sorted(os.sched_getaffinity(0)), load_start=os.getloadavg()[0], units=METRICS)
    require(len(info["cpu"]) == 1, "pin the run to one CPU")
    if not args.pilot:
        require(info["load_start"] < 12, info)
    info["samples"] = measure(args.base.resolve(strict=True), args.candidate.resolve(strict=True),
                              json.loads(args.reference.read_text()), 6 if args.pilot else len(ORDERS))
    info["load_end"] = os.getloadavg()[0]
    print(json.dumps(info, separators=(",", ":")))


if __name__ == "__main__":
    main()
