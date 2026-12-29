"""Check controls and optionally acquire pre-registered, sequential V1 windows."""
import argparse
import gzip
import os
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
from time import time_ns

from ..stage72 import require
from ..stage74 import digest, encoded, order
from ..stage83legacy import read
from ..stage87counter.__main__ import child, exchange
from ..stage87decode import HERE as PREVIOUS, LLVM, SOURCES as PUBLIC, STATIC
from . import CASES, LENGTHS, SOURCES, fixture, sha
from .checks import fingerprints, invalid, sequence, wrong

CPUS = (10, 12)
ROUNDS = 102
LABELS = ("base", "fast", "repeat")
KEYS = ("source", "cold", "long", "reuse", "error", "repair", "again")
TOOLS = dict(base=STATIC, repeat=STATIC, llvm=LLVM,
             fast=read(PREVIOUS / "builds.json")["builds"]["fast"]["compiler"])


def schedule():
    for cpu in CPUS:
        for i in range(1, ROUNDS+1):
            pos = (i-1) % len(CASES)
            for name in CASES[pos:] + CASES[:pos]:
                for label in order(0, i):
                    yield cpu, i, name, "fast" if label == "test" else label


def engines(name):
    for label in ("base", "fast"):
        yield label, "interpreter"
    if name == "narrow":
        yield "llvm", "orc"
    elif name == "mixed":
        yield "llvm", "reject"


def inputs(case):
    files = ({p: digest(path) for p, path in SOURCES.items()} if case.name == "mixed"
             else {case.source: PUBLIC[case.top][1]})
    for n in (2, LENGTHS[case.name]):
        files[case.file(n)] = sha(b"".join(case.lines[:n]))
    files["bad"] = sha(wrong(case, 1025)[0])
    faults = {"1024": sha(wrong(case, 1024)[0])}
    if case.name == "mixed":
        faults.update({key: sha(bad) for key, (bad, _) in invalid(case)})
    return dict(files=files, faults=faults, info=case.info)


def verify_files(folder, identity):
    for name, expected in identity["files"].items():
        require(digest(folder / name) == expected, "changed file " + name)


def sample(folder, exe, steps, *, control=False):
    metrics = {}
    with child(folder, exe, 1) as proc:
        for key, req, expected in steps:
            raw, timing = exchange(proc, req, False)
            require(raw == expected, f"{exe.name} {folder.name} {key}: response differs")
            if control:
                metrics[key] = [sha(req), sha(raw)]
            else:
                status = Path(f"/proc/{proc.pid}/status").read_text().splitlines()
                hwm = next(int(s.split()[1]) for s in status if s.startswith("VmHWM:"))
                metrics[key] = dict(**timing, peak_kib=hwm, response=sha(raw))
    return metrics


def collect(tools, out, *, expected_tools=TOOLS):
    def verify():
        require({k: digest(v) for k, v in tools.items()} == expected_tools, "changed program")

    verify()
    data = dict(tools=expected_tools, python=platform.python_version(), kernel=platform.release(),
                controls={}, inputs={}, timed={}, loads={}, intervals={}, samples=[])
    with TemporaryDirectory() as temp:
        root = Path(temp)
        tasks = {}
        for name in (*CASES, "narrow"):
            folder = root / name
            folder.mkdir()
            case = fixture(name, folder)
            data["inputs"][name] = inputs(case)
            checked = data["controls"][name] = {}
            for label, engine in engines(name):
                steps = sequence(case, engine, controls=True, root=folder)
                checked[label] = sample(folder, tools[label], steps, control=True)
            if name in CASES:
                tasks[name] = list(sequence(case, root=folder))
                data["timed"][name] = fingerprints(tasks[name])
                verify_files(folder, data["inputs"][name])
        print("Controls OK", flush=True)
        if out:
            for cpu, i, name, label in schedule():
                if str(cpu) not in data["intervals"]:
                    os.sched_setaffinity(0, {cpu})
                    print("Starting CPU", cpu, flush=True)
                    data["intervals"][str(cpu)] = {"start_ns": time_ns()}
                if f"{cpu}.{i}" not in data["loads"]:
                    data["loads"][f"{cpu}.{i}"] = os.getloadavg()
                timings = sample(root / name, tools[label], tasks[name])
                data["intervals"][str(cpu)]["end_ns"] = time_ns()
                data["samples"].append(dict(cpu=cpu, round=i, case=name, label=label,
                                            timings=timings))
            for name in CASES:
                verify_files(root / name, data["inputs"][name])
    verify()
    if out:
        with out.open("xb") as f:
            f.write(gzip.compress(encoded(data), mtime=0))
        print(len(data["samples"]), "processes")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("build", "base", "llvm"):
        cli.add_argument(key, type=Path)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--out", type=Path)
    args = cli.parse_args()
    if args.out and (args.out.exists() or args.out.suffix != ".gz"):
        cli.error("supply a new .gz file")
    tools = dict(base=args.base.resolve(), repeat=(args.build / "original").resolve(),
                 fast=(args.build / "fast").resolve(), llvm=args.llvm.resolve())
    collect(tools, args.out)
