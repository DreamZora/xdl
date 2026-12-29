"""Acquire the existing V1 workload twice, with direct and stdin-ready first writes."""
import argparse
import gzip
import os
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
from time import perf_counter_ns, time_ns

from ...stage72 import require
from ...stage74 import digest, encoded
from ...stage83legacy import read
from ...stage87counter.__main__ import child, exchange, stats
from ...stage87mixed import __main__ as mixed
from ...stage87paired import controls
from ...stage87startup.__main__ import ready
from ..build import identity
from . import CPUS, MODES, paired, receipt
from .report import PRIOR, REFERENCE, identities, review_controls


def first(proc, mode, req, begin):
    # Same clock boundaries as exchange(). Keep the initial write instant too,
    # so both startup-inclusive endpoints exclude the final /proc read.
    spawned = perf_counter_ns()
    if mode == "ready":
        ready(proc)
    checked = perf_counter_ns()
    cpu, wait = stats(proc.pid)
    start = perf_counter_ns()
    proc.stdin.write(req)
    proc.stdin.flush()
    head = proc.stdout.read(1)
    middle = perf_counter_ns()
    tail = proc.stdout.readline()
    end = perf_counter_ns()
    cpu2, wait2 = stats(proc.pid)
    timing = dict(first=middle-start, tail=end-middle, wall=end-start, cpu=cpu2-cpu, wait=wait2-wait)
    startup = dict(launch=spawned-begin, barrier=checked-spawned, stdin_ready=mode == "ready",
                   write=start-begin, to_first=middle-begin, to_reply=end-begin)
    return head + tail, timing, startup


def process(folder, program, steps, mode):
    metrics = {}
    begin = perf_counter_ns()
    with child(folder, program, 1) as proc:
        for key, req, expected in steps:
            if key == "source":
                raw, timing, startup = first(proc, mode, req, begin)
            else:
                raw, timing = exchange(proc, req, False)
            require(raw == expected, f"{program.name} {folder.name} {key}: response differs")
            status = Path(f"/proc/{proc.pid}/status").read_text().splitlines()
            hwm = next(int(s.split()[1]) for s in status if s.startswith("VmHWM:"))
            metrics[key] = dict(**timing, peak_kib=hwm, response=mixed.sha(raw))
    return dict(timings=metrics, startup=startup)


def prepare(programs, root, data):
    tasks = {}
    for name in (*mixed.CASES, "narrow"):
        folder = root / name
        folder.mkdir()
        case = mixed.fixture(name, folder)
        data["inputs"][name] = mixed.inputs(case)
        checked = data["controls"][name] = {}
        for label, engine in mixed.engines(name):
            steps = mixed.sequence(case, engine, controls=True, root=folder)
            checked[label] = mixed.sample(folder, programs[label], steps, control=True)
        if name in mixed.CASES:
            tasks[name] = list(mixed.sequence(case, root=folder))
            data["timed"][name] = mixed.fingerprints(tasks[name])
            mixed.verify_files(folder, data["inputs"][name])
    prior = read(PRIOR / "samples.json.gz")
    for key in ("controls", "inputs", "timed"):
        require(data[key] == prior[key], "changed " + key)
    return tasks


def collect(programs, controls_path, production):
    require(not review_controls(read(controls_path), production)["risks"], "extra binding peak")
    mask = os.sched_getaffinity(0)
    require(set(CPUS) <= mask and platform.machine() == "x86_64" and
            platform.system() == "Linux", "need Linux x86-64 with both CPUs")
    reference = digest(PRIOR / "samples.json.gz")
    require(reference == REFERENCE, "changed 87f")
    data = dict(tools=identities(production), python=platform.python_version(), kernel=platform.release(),
                controls={}, inputs={}, timed={}, loads={k: {} for k in MODES}, intervals={}, samples=[])
    with TemporaryDirectory() as temp:
        root = Path(temp)
        tasks = prepare(programs, root, data)
        gate = data["gate"] = dict(controls=digest(controls_path), build=digest(receipt(production)),
                                   reference=reference, load1=os.getloadavg()[0], time_ns=time_ns())
        require(0 <= gate["load1"] < 12, "load before first window")
        try:
            for cpu, i, name, label, mode in paired():
                if str(cpu) not in data["intervals"]:
                    os.sched_setaffinity(0, {cpu})
                    require(os.sched_getaffinity(0) == {cpu}, "affinity")
                    print("Starting CPU", cpu, flush=True)
                    data["intervals"][str(cpu)] = {"start_ns": time_ns()}
                if f"{cpu}.{i}" not in data["loads"][mode]:
                    data["loads"][mode][f"{cpu}.{i}"] = os.getloadavg()
                row = process(root / name, programs[label], tasks[name], mode)
                data["intervals"][str(cpu)]["end_ns"] = time_ns()
                data["samples"].append(dict(cpu=cpu, round=i, case=name, label=label, mode=mode, **row))
        finally:
            os.sched_setaffinity(0, mask)
        for name in mixed.CASES:
            mixed.verify_files(root / name, data["inputs"][name])
    return data


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--programs", type=Path, nargs=4, metavar=("A", "R", "B", "LLVM"), required=True)
    cli.add_argument("--production", action="store_true")
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--controls", action="store_true")
    mode.add_argument("--time", action="store_true")
    args = cli.parse_args()
    programs = dict(zip(("base", "repeat", "fast", "llvm"),
                        (p.resolve() for p in args.programs), strict=True))
    expected = identities(args.production)
    if args.production:
        # The common builder audits both complete trees and the static ELF files.
        root = programs["fast"].parents[4]
        require(identity(root, production=True) == read(receipt(True)), "revised build")
    require(not programs["base"].samefile(programs["repeat"]), "need independent rebuild")

    def check():
        require({k: digest(p) for k, p in programs.items()} == expected, "program changed")

    check()
    boundaries = args.folder / "controls.json.gz"
    out = boundaries if args.controls else args.folder / "samples.json.gz"
    require(not out.exists(), "archive exists")
    if args.controls:
        data = controls.collect(programs, expected_tools=expected)
        mixed.collect(programs, None, expected_tools=expected)
    else:
        data = collect(programs, boundaries, args.production)
    check()
    with out.open("xb") as stream:
        stream.write(gzip.compress(encoded(data), mtime=0))
    if args.controls:
        print("Extra peak risks", review_controls(read(out), args.production)["risks"])
    else:
        print(len(data["samples"]), "processes")


if __name__ == "__main__":
    main()
