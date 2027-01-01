"""Isolate the mode inventory change, then decode the matching physical images."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
from statistics import median
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report
from experiments.fabric import audit_timing as timing
from experiments.stage133bind.sandbox import libs
from experiments.stage186.benchmark import cases
from experiments.stage186.benchmark.__main__ import measurement_prefix, run_cli, save, version
from experiments.stage186.benchmark.cases import SEEDS, require
from experiments.stage186.benchmark.summary import ROUNDS, paired
from experiments.stage192.placement.__main__ import DESIGNS
from experiments.stage192.router.replay import decode

BEFORE = "1858f8fb0585c917049c1a0b81d95765cfc5d3e8c119716c714949628a49cf6c"
AFTER = "aab001129d1a0b0c10f0af9483f6cd085be34f7c0b68d808aff286ea74842cf3"
DESIGN = {
    "hx8k": dict(top="TraceTop.xum", sources=["TraceTop.xum", "TraceLane.xum"],
                 params=dict(RIGHT_STEP=3), timing=["board.xumt", "right.xumt"], images={}),
    "ccgm1a1": dict(top="masked_bank.xum", sources=["masked_bank.xum"],
                    params={}, timing=["masked_bank.xumt"], images=dict(DATA="table.hex")),
}
RESOURCES = {
    "hx8k": dict(clock=1, input=17, output=32, dff=16, lut=52),
    "ccgm1a1": dict(clock=1, input=34, output=20, dff=11, lut=26, ram_hold_2048x10=1),
}


def prepare(args, work, windows):
    revision = version("git", "rev-parse", "HEAD")
    programs, versions = {}, {}
    for arm in "ARB":
        role = "candidate" if arm == "B" else "baseline"
        build = args.build / role
        require((build / "revision").read_text().splitlines() == [revision, role], ("wrong build", arm))
        release = build / "target/release"
        exe = shutil.copy(release / "xumi", work / arm)
        probe = shutil.copy(release / "examples/synthesis_probe", work / f"{arm}-probe")
        versions[arm] = dict(revision=revision, role=role, version=version(exe, "--version"),
                             executable_bytes=exe.stat().st_size, probe_bytes=probe.stat().st_size)
        isolated = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv", *libs([probe]),
                    "--ro-bind", probe, "/probe", "--ro-bind", args.out / "inputs", "/input",
                    "--chdir", "/input", "--ro-bind", args.out / "design.json", "/design.json"]
        programs[arm] = measurement_prefix(exe), isolated
    cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
               if line.startswith("model name"))
    save(args.out / "environment.json",
         dict(programs=versions, family=args.family, cpu=cpu, windows=windows,
              baseline_reverse_diff=[BEFORE, AFTER, "src/fabric/synth.rs"], profile="release",
              uname=list(platform.uname()), python=platform.python_version(),
              rustc=version("rustc", "-Vv"), cargo=version("cargo", "-V"),
              bwrap=version("bwrap", "--version"), time=version("/usr/bin/time", "--version").splitlines()[0],
              data_sources=(args.data_root / "SOURCES").read_text(), rounds=ROUNDS, seeds=SEEDS,
              resident="not_run", board="not_run"))
    return programs


def measure(program, data, out, row):
    prefix, probe = program
    source = out / "inputs"
    result = out / "products" / str(row["seed"])
    with TemporaryDirectory() as tmp:
        receipt = run_cli(prefix, source, data, Path(tmp), row)
        chip = Path(tmp) / "design"
        report = cases.inspect(chip, receipt, source, row["workload"], row["seed"])
        require(report["resources"] == RESOURCES[row["part"]], report["resources"])
        for key in ("revision", "resources", "switches", "image_bytes"):
            row[key] = report[key]
        if result.exists():
            cases.compare(result, chip, report)
        else:
            shutil.copytree(chip, result)
        command = [*probe, "--ro-bind", data, "/data", "--ro-bind", chip / "circuit.json", "/circuit.json",
                   "/probe", "/data", "/design.json", "/circuit.json"]
        run = subprocess.run(command, capture_output=True, timeout=240)
        require(run.returncode == 0, ("probe", run.returncode, run.stderr[-2048:]))
        phases = json.loads(run.stdout)
        calls = phases["calls_ns"]
        require(len(calls) == 32 and min(calls) > 0, phases)
        row.update(phases, first_ns=calls[0], synthesis_ns=median(calls[1:]))


def replay(out, part, name, data):
    device = timing.read(data / "device.json")
    timing.check_library(part, device["timing"]["cells"])
    products = out / "products"
    layouts = {seed: timing.read(products / str(seed) / "layout.json") for seed in SEEDS}
    edges = timing.selected_switches(data / "switches.bin", layouts.values(), device)
    rows = []
    for seed, layout in layouts.items():
        print("Independent readback", part, name, seed, flush=True)
        root = products / str(seed)
        # External reference tool inputs remain outside the evidence bundle.
        with TemporaryDirectory() as tmp:
            physical = decode(root, Path(tmp) / "replay", part, name, data, out / "inputs/pins.json", seed)
        case = name if part == "ccgm1a1" else f"{part}/{name}"
        clocks = timing.audit(root, case, seed, device, layout, edges)
        rows.append(dict(seed=seed, samples=4125 if part == "ccgm1a1" else 1043,
                         timing=clocks, physical=physical))
    save(out / "replay.json", dict(checks=rows, board="not_run", signoff="not_verified"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--family", choices=DESIGNS, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir()
    args.out = args.out.resolve()
    args.data_root = args.data_root.resolve(strict=True)
    part, name = DESIGNS[args.family]
    package = cases.PARTS[args.family][part]
    data = args.data_root / f"{part}-{package}"
    design = cases.stage(args.out / "inputs", part, package, name)
    save(args.out / "design.json", DESIGN[part])
    cpus = sorted(os.sched_getaffinity(0))
    require(len(cpus) >= 2 and ROUNDS == 9 and SEEDS == (1, 7, 41), "expected two CPUs, nine rounds")
    windows = [cpus[0], cpus[-1]]
    samples = []
    with TemporaryDirectory() as tmp, new_report(args.out / "rows.jsonl").open("x") as log:
        programs = prepare(args, Path(tmp).resolve(), windows)
        for window, cpu in enumerate(windows):
            os.sched_setaffinity(0, {cpu})
            trials = []
            for i in range(ROUNDS):
                seed = SEEDS[i % 3]
                cycle = "ARB" if (i % 3 + window) % 2 else "ABR"
                start = (i // 3 + i % 3 + window) % 3
                order = cycle[start:] + cycle[:start]
                print(part, name, "window", window, "round", i + 1, "seed", seed, order, flush=True)
                trial = {}
                for position, arm in enumerate(order):
                    row = dict(part=part, package=package, workload=name, window=window, round=i + 1,
                               seed=seed, position=position, arm=arm, design=design)
                    try:
                        measure(programs[arm], data, args.out, row)
                    except Exception as exc:
                        row["failure"] = str(exc)
                        raise
                    finally:
                        print(json.dumps(row, separators=(",", ":")), file=log, flush=True)
                    trial[arm] = row
                trials.append(trial)
            samples.append(trials)
    os.sched_setaffinity(0, cpus)
    replay(args.out, part, name, data)
    metrics = [{key: paired(trials, key) for key in (
        "frontend_ns", "load_ns", "first_ns", "synthesis_ns", "wall_ns", "cpu_ns", "peak_kib"
    )} for trials in samples]
    for window, values in enumerate(metrics):
        for key, m in values.items():
            print(part, "window", window, key, round(m["arms"]["baseline"]["p50"]),
                  "->", round(m["arms"]["B"]["p50"]),
                  f"change {m['change']:+.1%}, noise {m['noise']:.1%}")
    save(args.out / "summary.json",
         dict(part=part, workload=name, windows=metrics,
              synthesis_improved=all(w["synthesis_ns"]["improved"] for w in metrics),
              investigate=[k for k in ("wall_ns", "peak_kib") if all(w[k]["regression"] for w in metrics)]))


if __name__ == "__main__":
    main()
