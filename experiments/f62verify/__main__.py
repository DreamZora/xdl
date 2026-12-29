"""Collect F62 controls, abbreviated screening or the original full mixed measurements."""
import argparse
import os
from pathlib import Path
import platform
import subprocess
from tempfile import TemporaryDirectory

from ..release_perf import BASE, engine_checks, programs, verify_engines
from ..release_perf.__main__ import save
from ..stage72 import encode, require
from ..stage74 import digest
from ..stage87mixed import CASES, fixture
from ..stage87mixed.__main__ import CPUS, collect, inputs, sample, schedule, verify_files
from ..stage87mixed.checks import sequence
from . import VERSION, comparisons, identities


def binary(exe, *, llvm=False):
    info = subprocess.check_output(["readelf", "-d", "-l", exe])
    require(b"libLLVM" in info if llvm else b"NEEDED" not in info and b"INTERP" not in info,
            "wrong executable type")
    return subprocess.check_output([exe, "--version"]).decode().strip()


def check(tools, ids):
    require({k: digest(v) for k, v in tools.items()} == ids, "compiler mismatch")
    require(binary(tools["base"]) == "xdl 1.0.0-rc.2", "wrong development build")
    require(binary(tools["fast"]) == binary(tools["llvm"], llvm=True) == f"xdl {VERSION}",
            "wrong release version")


def screen(root, base, candidate, cpu):
    tools = dict(base=base, repeat=base, fast=candidate)
    ids = {k: digest(v) for k, v in tools.items()}
    require(ids["base"] == BASE and binary(base) == "xdl 1.0.0-rc.2", "wrong reference")
    data = dict(mode="screen", tools=ids, cpu=cpu, version=binary(candidate), rounds=12,
                kernel=platform.release(), inputs={}, loads={}, samples=[])
    with TemporaryDirectory() as tmp:
        os.sched_setaffinity(0, {cpu})
        tasks = {}
        for name in CASES:
            folder = Path(tmp) / name
            folder.mkdir()
            case = fixture(name, folder)
            tasks[name] = list(sequence(case, root=folder))
            data["inputs"][name] = inputs(case)
            verify_files(folder, data["inputs"][name])
        for scheduled, i, name, label in schedule():
            if scheduled != CPUS[0] or i > data["rounds"]:
                break
            if str(i) not in data["loads"]:
                data["loads"][str(i)] = os.getloadavg()
            timings = sample(Path(tmp) / name, tools[label], tasks[name])
            data["samples"].append(dict(cpu=cpu, round=i, case=name, label=label, timings=timings))
        for name in CASES:
            verify_files(Path(tmp) / name, data["inputs"][name])
    require({k: digest(v) for k, v in tools.items()} == ids, "changed compiler")
    save(root / "screen.json.gz", data)
    points = comparisons(data["samples"], (cpu,))
    require(len(points) == 35 and len(data["samples"]) == 180, "incomplete screen")
    (root / "screen-summary.json").write_bytes(encode(dict(mode="screen", points=points, tools=ids)))
    print("Screen only, 12 rounds. Median and maximum wall time change (%) vs larger reference.")
    for key, point in points.items():
        print(f'{key:18} {point["wall_median_ns"]["pct"]:+7.2f} {point["wall_p95_ns"]["pct"]:+7.2f}')


def full(args):
    tools = programs(args.base.resolve(), args.candidate.resolve(), args.llvm.resolve())
    ids = identities(args.sha256, args.orc_sha256)
    check(tools, ids)
    engines = engine_checks(tools)
    require(verify_engines(engines) == 229, "engine controls")
    save(args.out / "controls.json.gz", dict(programs=ids, engines=engines))
    check(tools, ids)
    path = args.out / "mixed.json.gz"
    if args.mode == "control":
        collect(tools, None, expected_tools=ids)
        print("Controls only")
        return
    require(os.getloadavg()[0] < 12, "load before replay")
    collect(tools, path, expected_tools=ids)
    check(tools, ids)
    files = {p: digest(args.out / p) for p in ("controls.json.gz", "mixed.json.gz")}
    (args.out / "manifest.json").write_bytes(encode(dict(programs=ids, version=VERSION, files=files)))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="mode", required=True)
    for mode in ("screen", "measure", "control"):
        cmd = sub.add_parser(mode)
        for name in ("out", "base", "candidate"):
            cmd.add_argument(name, type=Path)
        if mode == "screen":
            cmd.add_argument("--cpu", type=int, default=10)
        else:
            cmd.add_argument("llvm", type=Path)
            cmd.add_argument("--sha256", required=True)
            cmd.add_argument("--orc-sha256", required=True)
    args = cli.parse_args()
    allowed = os.sched_getaffinity(0)
    args.out.mkdir(parents=True)
    try:
        if args.mode == "screen":
            screen(args.out, args.base.resolve(), args.candidate.resolve(), args.cpu)
        else:
            full(args)
    finally:
        os.sched_setaffinity(0, allowed)


if __name__ == "__main__":
    main()
