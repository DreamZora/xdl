"""Compare whole-net and branch routing on the same binary and boardless inputs."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report
from experiments.stage186.benchmark import cases
from experiments.stage186.benchmark.__main__ import measurement_prefix, run_cli, save, version
from experiments.stage186.benchmark.cases import SEEDS, require
from experiments.stage186.benchmark.summary import ROUNDS, paired
from experiments.stage192.placement.__main__ import DESIGNS

MODES = dict(A="negotiated", R="negotiated", B="branch-1", S="branch-1", P="branch-2")


def build_probe():
    command = ["cargo", "test", "--locked", "--release", "--no-run", "--test",
               "fabric_router_probe", "--message-format=json-render-diagnostics"]
    build = subprocess.check_output(command, text=True)
    probe, = (Path(record["executable"]) for record in map(json.loads, build.splitlines())
              if record["reason"] == "compiler-artifact" and record["target"]["name"] == "fabric_router_probe")
    return probe


def prepare(args, root, windows):
    probe = build_probe()
    programs = {}
    for arm in MODES:
        exe = shutil.copy(args.xumi, root / arm)
        programs[arm] = measurement_prefix(exe), shutil.copy(probe, root / f"{arm}-probe")
    cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
               if line.startswith("model name"))
    save(args.out / "environment.json",
         dict(revision=version("git", "rev-parse", "HEAD"), family=args.family, modes=MODES,
              cpu=cpu, windows=windows, uname=list(platform.uname()), python=platform.python_version(),
              rustc=version("rustc", "-Vv"), cargo=version("cargo", "-V"), xumi=version(args.xumi, "--version"),
              bwrap=version("bwrap", "--version"), time=version("/usr/bin/time", "--version").splitlines()[0],
              data_sources=(args.data_root / "SOURCES").read_text(), rounds=ROUNDS, seeds=SEEDS,
              resident="not_run", board="not_run"))
    return programs


def measure(program, data, out, row):
    prefix, probe = program
    source = out / "inputs"
    seed = row["seed"]
    mode = MODES[row["arm"]]
    solver, _, threads = mode.partition("-")
    row["design"] += ["--solver", solver]
    if threads:
        row["design"] += ["--threads", threads]
    result = out / "products" / solver / str(seed)
    with TemporaryDirectory() as tmp:
        receipt = run_cli(prefix, source, data, tmp, row)
        chip = Path(tmp) / "design"
        report = cases.inspect(chip, receipt, source, row["workload"], seed)
        expected = {"branch": {"threads": int(threads)}} if threads else "negotiated"
        require(report["solver"] == expected, ("solver", expected, report["solver"]))
        for key in ("revision", "resources", "switches", "image_bytes"):
            row[key] = report[key]
        if threads:
            row["work"] = report["router"]
            require(row["work"]["visited_edges"] > 0, "no branch search recorded")
        if result.exists():
            cases.compare(result, chip, report)
            if threads:
                original = json.loads((result / "report.json").read_bytes())
                require(row["work"] == original["router"], "different search work for same seed")
        else:
            shutil.copytree(chip, result)
        other = out / "products" / ("negotiated" if threads else "branch") / str(seed)
        if other.exists():
            require((other / "circuit.json").read_bytes() == (chip / "circuit.json").read_bytes(),
                    "solver changed the input circuit")
            reference = json.loads((other / "report.json").read_bytes())
            for key in ("revision", "data_sha256", "constraints", "resources"):
                require(reference[key] == report[key], f"different problem: {key}")

        run = subprocess.run([probe, "--ignored", "--exact", "delivered_route", "--nocapture"],
                             cwd=chip, text=True, capture_output=True, timeout=240,
                             env=dict(os.environ, XUMI_ROUTER_SOLVER=mode, XUMI_ROUTER_DATA=str(data),
                                      XUMI_ROUTER_PINS=str(source / "pins.json"), XUMI_ROUTER_SEED=str(seed)))
        require(run.returncode == 0, ("probe", run.returncode, run.stderr[-2048:]))
        phases, = (json.loads(line.split("router_work ", 1)[1]) for line in run.stdout.splitlines()
                   if "router_work " in line)
        require(phases["pnr_ns"] >= phases["indexed_route_ns"] > 0, phases)
        row.update(phases)


def summarize(windows, arms):
    results = []
    for trials in windows:
        mapped = [{alias: t[arm] for alias, arm in zip("ARB", arms, strict=True)} for t in trials]
        results.append({key: paired(mapped, key)
                        for key in ("indexed_route_ns", "pnr_ns", "wall_ns", "cpu_ns", "peak_kib")})
    return dict(arms=dict(zip("ARB", arms, strict=True)), windows=results,
                search_improved=all(w["indexed_route_ns"]["improved"] for w in results),
                investigate=[k for k in ("wall_ns", "peak_kib") if all(w[k]["regression"] for w in results)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xumi", type=Path, required=True)
    parser.add_argument("--family", choices=DESIGNS, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.data_root = args.data_root.resolve(strict=True)
    args.out.mkdir()
    args.out = args.out.resolve()
    part, name = DESIGNS[args.family]
    package = cases.PARTS[args.family][part]
    data = args.data_root / f"{part}-{package}"
    design = cases.stage(args.out / "inputs", part, package, name)
    cpus = sorted(os.sched_getaffinity(0))
    require(len(cpus) >= 2 and ROUNDS == 9 and SEEDS == (1, 7, 41), "need two CPUs and nine rounds")
    windows = [cpus[:2], cpus[-2:]]
    samples = []
    with TemporaryDirectory() as tmp, new_report(args.out / "rows.jsonl").open("x") as log:
        programs = prepare(args, Path(tmp).resolve(), windows)
        for window, pair in enumerate(windows):
            os.sched_setaffinity(0, pair)
            trials = []
            for i in range(ROUNDS):
                seed = SEEDS[i % 3]
                cycle = "ABRSP" if not window else "PSRBA"
                start = (i + window) % len(cycle)
                order = cycle[start:] + cycle[:start]
                print(part, name, "window", window, "round", i + 1, "seed", seed, order, flush=True)
                trial = {}
                for position, arm in enumerate(order):
                    row = dict(part=part, package=package, workload=name, window=window, round=i + 1,
                               seed=seed, position=position, arm=arm, design=design.copy())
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
    save(args.out / "summary.json",
         dict(part=part, workload=name, branch=summarize(samples, "ARB"),
              parallel=summarize(samples, "BSP"), combined=summarize(samples, "ARP")))


if __name__ == "__main__":
    main()
