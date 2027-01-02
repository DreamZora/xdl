"""Compare search implementations without changing either routing algorithm."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from experiments.stage186.benchmark import cases
from experiments.stage186.benchmark.__main__ import measurement_prefix, run_cli, save, version
from experiments.stage186.benchmark.cases import SEEDS, require
from experiments.stage186.benchmark.summary import ROUNDS, paired
from experiments.stage192.placement.__main__ import DESIGNS

BASE = "7719ed931b453e9d2beccb9a683c404fd8a7df31e9726f6f5baa3cd39e61e807"
BUCKETED = "a11470cfad45f0865d86461130346f4b20b014429b4d3a60191d437d80aaae5e"
COMPACT = "b7b966bcffbf00d312807939f002079ffbf3a8f4f9e88bece605287024b74e36"
SOLVERS = ("negotiated", "branch")
PHASES = ("indexed_route_ns", "pnr_ns")
CLI = ("wall_ns", "cpu_ns", "peak_kib")


def prepare(args, work, windows):
    revision = version("git", "rev-parse", "HEAD")
    base = args.baseline
    programs, versions = {}, {}
    for arm in "ARB":
        build = args.build / ("candidate" if arm == "B" else "baseline")
        source, search = (build / "revision").read_text().splitlines()
        require(source == revision and search == (revision if arm == "B" else base),
                ("wrong search revision", source, search))
        release = build / "target/release"
        exe = shutil.copy(release / "xumi", work / arm)
        probe = shutil.copy(release / "route-probe", work / f"{arm}-probe")
        programs[arm] = measurement_prefix(exe), probe
        versions[arm] = dict(source=source, search=search, version=version(exe, "--version"),
                             executable_bytes=exe.stat().st_size, probe_bytes=probe.stat().st_size)
    cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
               if line.startswith("model name"))
    save(args.out / "environment.json",
         dict(programs=versions, family=args.family, cpu=cpu, windows=windows, uname=list(platform.uname()),
              rustc=version("rustc", "-Vv"), cargo=version("cargo", "-V"), python=platform.python_version(),
              time=version("/usr/bin/time", "--version").splitlines()[0], bwrap=version("bwrap", "--version"),
              data_sources=(args.data_root / "SOURCES").read_text(), seeds=SEEDS, rounds=ROUNDS,
              branch_cli_rounds=ROUNDS if base != BASE else len(SEEDS),
              board="not_run", resident="not_run"))
    return programs


def produce(prefix, data, out, row, result):
    source = out / "inputs"
    solver, seed = row["solver"], row["seed"]
    with TemporaryDirectory() as tmp:
        chip = Path(tmp) / "design"
        try:
            receipt = run_cli(prefix, source, data, tmp, row)
            report = cases.inspect(chip, receipt, source, row["workload"], seed)
            if solver == "branch":
                require(report["solver"] == {"branch": {"threads": row["threads"]}}, report["solver"])
                row["work"] = report["router"]
                require(row["work"]["visited_edges"] > 0, "no branch search recorded")
            else:
                require("solver" not in report and "router" not in report, "expected default solver")
            for key in ("revision", "resources", "switches", "image_bytes"):
                row[key] = report[key]
            if result.exists():
                cases.compare(result, chip, report)
                if solver == "branch":
                    original = json.loads((result / "report.json").read_bytes())
                    require(row["work"] == original["router"], "branch search work changed")
            else:
                shutil.copytree(chip, result)
            other = out / "products" / ("branch" if solver == "negotiated" else "negotiated") / str(seed)
            if other.exists():
                require((other / "circuit.json").read_bytes() == (chip / "circuit.json").read_bytes(),
                        "solver changed the circuit")
                reference = json.loads((other / "report.json").read_bytes())
                for key in ("revision", "data_sha256", "constraints", "resources"):
                    require(reference[key] == report[key], f"solver changed {key}")
        except Exception:
            if chip.is_dir():
                shutil.copytree(chip, out / "failure")
            raise


def measure(program, data, out, row):
    prefix, probe = program
    result = out / "products" / row["solver"] / str(row["seed"])
    if row["full_delivery"]:
        produce(prefix, data, out, row, result)
    # The probe restores the same verified circuit, then checks its own
    # solution against the saved layout and image after both timers stop.
    mode = f'branch-{row["threads"]}' if row["solver"] == "branch" else "negotiated"
    run = subprocess.run([probe, "--ignored", "--exact", "delivered_route", "--nocapture"],
                         cwd=result, text=True, capture_output=True, timeout=240,
                         env=dict(os.environ, XUMI_ROUTER_SOLVER=mode, XUMI_ROUTER_DATA=str(data),
                                  XUMI_ROUTER_PINS=str(out / "inputs/pins.json"),
                                  XUMI_ROUTER_SEED=str(row["seed"])))
    require(run.returncode == 0, ("probe", run.returncode, run.stderr[:2048]))
    phases, = (json.loads(line.split("router_work ", 1)[1]) for line in run.stdout.splitlines()
               if "router_work " in line)
    require(phases["pnr_ns"] >= phases["indexed_route_ns"] > 0, phases)
    row.update(phases)


def summarize(solver, windows, all_modes):
    complete = solver == "negotiated" or all_modes
    metrics = PHASES + CLI if complete else PHASES
    values = [{name: paired(trials, name) for name in metrics} for trials in windows]
    result = dict(windows=values, search_improved=all(w["indexed_route_ns"]["improved"] for w in values),
                  pnr_improved=all(w["pnr_ns"]["improved"] for w in values))
    if complete:
        tracked = ("wall_ns", "peak_kib", *PHASES) if all_modes else ("wall_ns", "peak_kib")
        result["investigate"] = [k for k in tracked if all(w[k]["regression"] for w in values)]
        if all_modes:
            result["peak_improved"] = all(w["peak_kib"]["improved"] for w in values)
    else:
        # Three CLI comparisons per window are checks, not a performance verdict.
        result["cli_observations"] = [sum(r["full_delivery"] for trial in w for r in trial.values())
                                      for w in windows]
    return result


def replay(args):
    # Keep the third-party models and simulator binaries out of the archive.
    with TemporaryDirectory() as tmp:
        out = Path(tmp) / "decoded"
        command = [sys.executable, "-B", "-m", "experiments.stage192.router.replay",
                   "--family", args.family, "--data-root", args.data_root, "--run", args.out, "--out", out]
        with new_report(args.out / "replay.log").open("x") as log:
            subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True)
        raw = (out / "checks.json").read_text()
        checks = json.loads(raw)
        require([(c["solver"], c["seed"]) for c in checks["checks"]] ==
                [(s, seed) for s in SOLVERS for seed in SEEDS], "incomplete image replay")
        save_report(new_report(args.out / "checks.json"), raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--family", choices=DESIGNS, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--out", type=new_report, required=True)
    comparison = parser.add_mutually_exclusive_group()
    comparison.add_argument("--workspace", action="store_const", dest="baseline", const=BUCKETED,
                            help="compare against bucketed search")
    comparison.add_argument("--locality", action="store_const", dest="baseline", const=COMPACT,
                            help="compare against direction-separated compact search")
    parser.set_defaults(baseline=BASE)
    args = parser.parse_args()
    args.out.mkdir()
    args.out = args.out.resolve()
    args.data_root = args.data_root.resolve(strict=True)
    part, name = DESIGNS[args.family]
    package = cases.PARTS[args.family][part]
    data = args.data_root / f"{part}-{package}"
    design = cases.stage(args.out / "inputs", part, package, name)
    cpus = sorted(os.sched_getaffinity(0))
    require(len(cpus) >= 2 and ROUNDS == 9 and SEEDS == (1, 7, 41), "need two CPUs and nine rounds")
    windows = [cpus[0], cpus[-1]]
    pairs = [cpus[:2], cpus[-2:]]
    all_modes = args.baseline != BASE
    modes = (*SOLVERS, "parallel") if all_modes else SOLVERS
    samples = {s: [[], []] for s in modes}
    with TemporaryDirectory() as tmp, new_report(args.out / "rows.jsonl").open("x") as log:
        programs = prepare(args, Path(tmp).resolve(), pairs if all_modes else windows)
        for window, cpu in enumerate(windows):
            for i in range(ROUNDS):
                seed = SEEDS[i % 3]
                # Each seed sees every arm in all positions; reverse in window 2.
                cycle = "ARB" if (i % 3 + window) % 2 else "ABR"
                start = (i // 3 + i % 3 + window) % 3
                order = cycle[start:] + cycle[:start]
                for mode in (reversed(modes) if (i + window) % 2 else modes):
                    solver = "branch" if mode == "parallel" else mode
                    threads = 2 if mode == "parallel" else 1
                    os.sched_setaffinity(0, pairs[window] if threads == 2 else {cpu})
                    print(part, mode, "window", window, "round", i + 1, "seed", seed, order, flush=True)
                    trial = {}
                    for position, arm in enumerate(order):
                        row = dict(part=part, package=package, workload=name, window=window, round=i + 1,
                                   seed=seed, position=position, arm=arm, solver=solver,
                                   threads=threads, full_delivery=all_modes or solver == "negotiated" or i < len(SEEDS))
                        if row["full_delivery"]:
                            row["design"] = design if solver == "negotiated" else [
                                *design, "--solver", "branch", "--threads", str(threads)]
                        try:
                            measure(programs[arm], data, args.out, row)
                        except Exception as error:
                            row["failure"] = str(error)
                            raise
                        finally:
                            print(json.dumps(row, separators=(",", ":")), file=log, flush=True)
                        trial[arm] = row
                    samples[mode][window].append(trial)
    os.sched_setaffinity(0, cpus)
    replay(args)
    save(args.out / "summary.json", dict(part=part, workload=name,
                                         **{s: summarize(s, trials, all_modes) for s, trials in samples.items()}))


if __name__ == "__main__":
    main()
