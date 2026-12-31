"""Run two real Xumi latch exports through three pinned libraries, one corner at a time."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ...stage7d.measure import digest, version
from .analyze import SCENES, analyze, crosscheck, require
from .build import CELLS, FORMATS, HERE, export, map_design, targets


def run_sta(folder, lib, level, scene):
    env = dict(os.environ, LIBFILE=str(lib), LEVEL=level, SCENE=scene)
    start = perf_counter_ns()
    proc = subprocess.run(["sta", "-no_init", "-no_splash", "-exit", HERE/"check.tcl"],
                          cwd=folder, text=True, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, timeout=30)
    elapsed = perf_counter_ns()-start
    if proc.returncode:
        raise ValueError(f"{level}/{scene}: sta exit {proc.returncode} {proc.stdout[:500]}")
    try:
        result = analyze(proc.stdout, level, scene)
    except ValueError as exc:
        raise ValueError(f"{lib.name} {level}/{scene}: {exc}") from exc
    return result, proc.stdout, elapsed


def run(compiler, libdir, jobs):
    models, typical = targets(libdir)
    tools = dict(binary=digest(compiler), xumi=version(compiler, "--version"), sta=version("sta", "-version"),
                 yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"), vvp=version("vvp", "-V"))
    require(tools["sta"] == "2.0.17", f"unsupported OpenSTA {tools['sta']}")
    logs = {}
    summary = dict(tools=tools, libraries={name: digest(p) for name, p in models.items()},
                   scripts={k: digest(HERE/k) for k in ("latch_map.v", "check.tcl")}, designs={}, sta_ns={})
    with TemporaryDirectory(prefix="xumi-borrow-") as tmp, ThreadPoolExecutor(max_workers=jobs) as pool:
        for level in CELLS:
            work = Path(tmp)/level
            work.mkdir()
            project = export(work, compiler, level)
            start = perf_counter_ns()
            project["exports"] = {fmt: map_design(work, level, fmt, models[typical]) for fmt in FORMATS}
            project["map_model_ns"] = perf_counter_ns()-start
            require(len({v["netlist_sha256"] for v in project["exports"].values()}) == 1,
                    "Verilog and RTLIL bound different netlists")
            project["scenes"] = {}
            for corner, lib in models.items():
                cases = {}
                tasks = {(fmt, scene): pool.submit(run_sta, work/fmt, lib, level, scene)
                         for fmt in FORMATS for scene in SCENES}
                for (fmt, scene), task in tasks.items():
                    result, log, elapsed = task.result()
                    key = f"{level}/{corner}/{scene}"
                    require(cases.setdefault(scene, result) == result and logs.setdefault(key, log) == log,
                            f"different STA results for {key}")
                    summary["sta_ns"][f"{fmt}/{key}"] = elapsed
                crosscheck(cases, level)
                project["scenes"][corner] = cases
                print(level, corner, "D caps", *(cases["base"]["checks"]["setup."+edge]["cap"]
                                                   for edge in ("rise", "fall")), "ns", flush=True)
            summary["designs"][level] = project
    require(tools["binary"] == digest(compiler), "compiler changed during run")
    corpus = json.dumps(logs, sort_keys=True).encode()
    summary["logs_sha256"] = sha256(corpus).hexdigest()
    return summary, gzip.compress(corpus, mtime=0)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--libs", type=Path, required=True)
    cli.add_argument("--jobs", type=int, default=1)
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    if args.jobs < 1:
        cli.error("expected a positive job count")
    report, logs = run(args.compiler.resolve(strict=True), args.libs.resolve(strict=True), args.jobs)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out/"results.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
        (args.out/"reports.json.gz").write_bytes(logs)
    print("PASS", len(report["sta_ns"]), "OpenSTA processes, expected violations and rejected scenes included")


if __name__ == "__main__":
    main()
