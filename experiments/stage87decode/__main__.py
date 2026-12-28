"""Run two interleaved V1 windows. Match every response before saving timings."""
import argparse
import gzip
from itertools import permutations
import json
import os
from pathlib import Path
import platform
from tempfile import TemporaryDirectory

from ..stage72 import encode, require
from ..stage74 import digest, encoded, order
from ..stage83legacy import read
from ..stage87counter.__main__ import child, exchange
from . import CASES, JIT, LENGTHS, LLVM, STATIC, Fixture
from .checks import exercise, limits, mismatch


def labels(name, i):
    groups = [
        tuple("fast" if k == "test" else k for k in order(0, i)),
        ("probe", "fast_probe")[::1 if i % 2 else -1],
        (),
    ]
    if name in ("pipe", "alu"):
        groups[2] = list(permutations(("llvm", "orc", "jit_probe")))[(i-1) % 6]
    for group in list(permutations(groups))[(i+1) % 6]:
        yield from group


def schedule():
    for cpu in (10, 12):
        for i in range(1, 13):
            pos = (i-1) % len(CASES)
            for name in CASES[pos:] + CASES[:pos]:
                for label in labels(name, i):
                    yield cpu, i, name, label


def prepare(root, case, tools):
    checked = {}
    for label in sorted(labels(case.name, 1)):
        if label != "repeat":
            result = exercise(root, case, tools[label], label)
            require(not checked or result == checked["base"], "different diagnostic")
            checked[label] = result
    line, _ = mismatch(case, 1025)
    (root / "bad").write_bytes(b"".join(case.lines[:1024]) + line + b"{broken\n")
    diag = checked["base"]["1025"]["diagnostic"]
    head = encoded(dict(version=1, ok=False, diagnostic=diag))[:-2]
    case.bad = head + b',"trace":[' + b",".join(case.views[:1024]) + b"]}\n"
    return checked


def sample(root, case, exe, label, lengths=LENGTHS):
    probe = label in ("probe", "fast_probe")
    engine = "orc" if label in ("orc", "jit_probe") else "interpreter"
    metrics = {}
    with child(root, exe, 1) as proc:
        warm, _ = exchange(proc, case.request(), probe)
        require(warm == encoded(dict(version=1, artifacts={}, ok=True, top=case.top,
                                     plan_reused=False, rebuilt=[case.top], reused=[],
                                     timing_rebound=True)), "initial build")
        for key, n in (("cold", 2), *((str(k), k) for k in lengths), ("error", 0), ("repair", 2)):
            path = case.file(n) if n else "bad"
            raw, record = exchange(proc, case.request(path, engine), probe)
            expected = case.gold[n, engine, key != "cold"] if n else case.bad
            require(raw == expected, f"{label} {case.name} {key}: different reply")
            if label == "jit_probe":
                record["jit"] = dict(zip(JIT, json.loads(proc.stderr.readline()), strict=True))
            metrics[key] = record
        lines = Path(f"/proc/{proc.pid}/status").read_text().splitlines()
        peak = int(next(l.split()[1] for l in lines if l.startswith("VmHWM:")))
    return dict(timings=metrics, peak_kib=peak)


def collect(work, base, llvm, out):
    builds = read(work / "builds.json")
    tools = {k: work / k for k in builds["builds"]}
    tools.update(base=base, repeat=base, llvm=llvm, orc=llvm)

    def verify():
        require(digest(base) == STATIC and digest(llvm) == LLVM and
                all(digest(tools[k]) == v["compiler"] for k, v in builds["builds"].items()),
                "changed program")

    verify()
    data = dict(static=STATIC, llvm=LLVM, build=builds, python=platform.python_version(),
                kernel=platform.release(), loads={}, inputs={}, checks={}, samples=[])
    with TemporaryDirectory() as temp:
        root = Path(temp)
        cases = {}
        for name in CASES:
            folder = root / name
            folder.mkdir()
            case = cases[name] = Fixture(name, folder)
            data["inputs"][name] = case.info
            data["checks"][name] = prepare(folder, case, tools)
        data["limits"] = limits(root, Fixture("pipe", root), Fixture("event", root), tools)
        for cpu, i, name, label in schedule():
            if os.sched_getaffinity(0) != {cpu}:
                os.sched_setaffinity(0, {cpu})
            data["loads"].setdefault(f"{cpu}.{i}", os.getloadavg())
            row = sample(root / name, cases[name], tools[label], label)
            data["samples"].append(dict(cpu=cpu, round=i, case=name, label=label, **row))
        for name, case in cases.items():
            folder = root / name
            require(digest(folder / case.source) == case.info["source"]
                    and all(digest(folder / case.file(n)) == case.info["files"][str(n)]["input"]
                            for n in LENGTHS), "changed stimulus")
    verify()
    with out.open("xb") as f:
        f.write(gzip.compress(encode(data), mtime=0))
    print(len(data["samples"]), "processes")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ("work", "base", "llvm"):
        cli.add_argument(arg, type=Path)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    collect(args.work.resolve(), args.base.resolve(), args.llvm.resolve(), args.out)
