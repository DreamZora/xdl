"""Measure a single placement change on the same host as the full scan."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report
from experiments.stage133bind.sandbox import libs
from experiments.stage186.benchmark import cases
from experiments.stage186.benchmark.__main__ import run_cli, save, version
from experiments.stage186.benchmark.cases import SEEDS, require
from experiments.stage186.benchmark.summary import METRICS, ROUNDS, paired

BASE = "31237d1289e5e0c9a443b91530cd53d6dff3112280bf362ce2bbdd0c0df186ed"
DESIGNS = {"ice40": ("hx8k", "workload"), "gatemate": ("ccgm1a1", "masked_bank")}


def prepare(args, work, windows):
    revision = version("git", "rev-parse", "HEAD")
    programs, versions = {}, {}
    for arm in "ARB":
        build = args.build / ("candidate" if arm == "B" else "baseline")
        source, placer = (build / "revision").read_text().splitlines()
        require(source == revision and placer == (revision if arm == "B" else BASE),
                ("wrong build", source, placer))
        release = build / "target/release"
        exe = shutil.copy(release / "xumi", work / arm)
        probe = shutil.copy(release / "examples/fabric_measure", work / f"{arm}-probe")
        versions[arm] = dict(source=source, placer=placer, version=version(exe, "--version"),
                             executable_bytes=exe.stat().st_size, probe_bytes=probe.stat().st_size)
        prefix = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv", "--tmpfs", "/tmp",
                  "--ro-bind", exe, "/xumi", *libs([exe])]
        programs[arm] = prefix, probe
    cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
               if line.startswith("model name"))
    save(args.out / "environment.json",
         dict(programs=versions, family=args.family, cpu=cpu, windows=windows,
              uname=list(platform.uname()), python=platform.python_version(),
              rustc=version("rustc", "-Vv"), cargo=version("cargo", "-V"),
              bwrap=version("bwrap", "--version"), data_sources=(args.data_root / "SOURCES").read_text(),
              rounds=ROUNDS, seeds=SEEDS, resident="not_run", board="not_run"))
    return programs


def measure(program, data, out, row):
    prefix, probe = program
    source = out / "inputs"
    result = out / "products" / str(row["seed"])
    with TemporaryDirectory() as tmp:
        command = [*prefix, "--ro-bind", source, "/input", "--chdir", "/input",
                   "--ro-bind", data, "/data", "--bind", tmp, "/out", "/xumi",
                   "implement", *row["design"], "--device-data", "/data", "--pins", "pins.json",
                   "--seed", str(row["seed"]), "--out", "/out/design"]
        receipt = run_cli(command, row)
        chip = Path(tmp) / "design"
        report = cases.inspect(chip, receipt, source, row["workload"], row["seed"])
        for key in ("revision", "resources", "switches", "image_bytes"):
            row[key] = report[key]
        if result.exists():
            cases.compare(result, chip, report)
        else:
            shutil.copytree(chip, result)

        # Both revisions already have Incoming. Use the exact same indexed
        # probe for A/R/B and keep the CLI walls separate from the probe.
        run = subprocess.run([probe, data, source / "pins.json", str(row["seed"])], cwd=chip,
                             capture_output=True, timeout=240)
        require(run.returncode == 0, ("probe", run.returncode, run.stderr[-2048:]))
        phases = json.loads(run.stdout)
        require(phases["index_ns"] > 0 and phases["indexed_route_ns"] > 0, phases)
        require(phases["edges"] >= phases["inbound"] >= report["switches"] > 0, phases)
        row.update(phases)


def replay(args, data):
    command = ["cargo", "test", "--locked", "--release", "--target-dir", "target", "--lib",
               "fabric::pnr::place::tests::delivered_placement_work", "--", "--exact",
               "--ignored", "--nocapture"]
    run = subprocess.run(command, cwd=args.build / "candidate", timeout=240, text=True,
                         env=dict(os.environ, XUMI_FABRIC_DATA=str(data), XUMI_PLACEMENT_RUN=str(args.out)),
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    print(run.stdout, flush=True)
    run.check_returncode()
    work = [json.loads(line.removeprefix("placement_work ")) for line in run.stdout.splitlines()
            if line.startswith("placement_work ")]
    require(tuple(row["seed"] for row in work) == SEEDS, "missing seed replay")
    return work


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
                # Rotate every arm through every position for each seed.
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
    work = replay(args, data)
    metrics = [{key: paired(trials, key) for key in (*METRICS, "index_ns", "indexed_route_ns")}
               for trials in samples]
    for window, values in enumerate(metrics):
        for key in ("indexed_route_ns", "pnr_ns", "wall_ns", "peak_kib"):
            m = values[key]
            print(part, "window", window, key, round(m["arms"]["baseline"]["p50"]),
                  "->", round(m["arms"]["B"]["p50"]),
                  f"change {m['change']:+.1%}, noise {m['noise']:.1%}")
    save(args.out / "summary.json",
         dict(part=part, workload=name, work=work, windows=metrics,
              search_improved=all(w["indexed_route_ns"]["improved"] for w in metrics),
              investigate=[k for k in ("wall_ns", "peak_kib") if all(w[k]["regression"] for w in metrics)]))


if __name__ == "__main__":
    main()
