"""Pair isolated Xumi deliveries, followed by separate native phase probes."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import perf_counter_ns

from experiments.evidence_output import new_report, save_report
from experiments.stage133bind.sandbox import libs
from . import cases
from .cases import PARTS, SEEDS, LUT, require
from .summary import METRICS, ROUNDS, paired, summarize


def save(path, data):
    save_report(new_report(path), json.dumps(data, indent=2) + "\n")


def version(*args):
    return subprocess.check_output(args, text=True).strip()


def measurement_prefix(exe):
    timer = Path("/usr/bin/time")
    return ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv", "--tmpfs", "/tmp",
            "--ro-bind", exe, "/xumi", "--ro-bind", timer, "/time", *libs([exe, timer])]


def prepare(args, work, cpus):
    revisions = {r: (args.build / r / "revision").read_text().strip()
                 for r in ("baseline", "candidate")}
    require(revisions["baseline"] == "f2976c1e3f6f32b6db91119f777f2a2f0891092a5832df428eb4f3a1aabbf91c"
            and revisions["candidate"] == version("git", "rev-parse", "HEAD"), revisions)
    programs, versions = {}, {}
    for arm in "ARB":
        role = "candidate" if arm == "B" else "baseline"
        release = args.build / role / "target/release"
        exe = shutil.copy(release / "xumi", work / arm)
        probe = shutil.copy(release / "examples/fabric_measure", work / f"{arm}-probe")
        versions[arm] = dict(revision=revisions[role], version=version(exe, "--version"),
                             executable_bytes=exe.stat().st_size, probe_bytes=probe.stat().st_size)
        programs[arm] = measurement_prefix(exe), probe
    cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
               if line.startswith("model name"))
    save(args.out / "environment.json",
         dict(programs=versions, family=args.family, cpu=cpu, windows=cpus, uname=list(platform.uname()),
              python=platform.python_version(), rustc=version("rustc", "-Vv"),
              cargo=version("cargo", "-V"), bwrap=version("bwrap", "--version"),
              time=version("/usr/bin/time", "--version").splitlines()[0],
              data_sources=(args.data / "SOURCES").read_text(), screen_only=args.screen_only,
              rounds=ROUNDS, seeds=SEEDS, resident="not_run", board="not_run"))
    return programs


def run_cli(prefix, source, data, tmp, row):
    # wait4 on the outer bwrap monitor misses the producer. Give time one
    # direct child and a separate output file outside the delivery directory.
    with NamedTemporaryFile() as usage:
        command = [*prefix, "--ro-bind", source, "/input", "--chdir", "/input",
                   "--ro-bind", data, "/data", "--bind", tmp, "/out",
                   "--bind", usage.name, "/usage",
                   "/time", "-f", "%U %S %M %x", "-o", "/usage", "/xumi",
                   "implement", *row["design"], "--device-data", "/data", "--pins", "pins.json",
                   "--seed", str(row["seed"]), "--out", "/out/design"]
        start = perf_counter_ns()
        try:
            run = subprocess.run(command, capture_output=True, timeout=240)
        except subprocess.TimeoutExpired:
            row.update(timed_out=True, wall_ns=perf_counter_ns() - start)
            raise
        row.update(wall_ns=perf_counter_ns() - start, exit=run.returncode, timed_out=False)
        require(run.returncode == 0, (row, run.stderr[-2048:]))
        user, system, peak, status = usage.read().split()
    row.update(cpu_ns=round((float(user) + float(system)) * 1e9),
               peak_kib=int(peak), resource_source="time:/xumi")
    require(int(status) == run.returncode and row["cpu_ns"] > 0, ("invalid CLI accounting", row))
    # Both schema 1 loaders have both input buffers resident before parsing.
    size = sum((data / name).stat().st_size for name in ("device.json", "switches.bin"))
    require(row["peak_kib"] * 1024 >= size, ("peak below resident device buffers", size, row))
    return run.stdout


def measure(program, source, data, result, row):
    prefix, probe = program
    seed = str(row["seed"])
    with TemporaryDirectory() as tmp:
        receipt = run_cli(prefix, source, data, tmp, row)
        chip = Path(tmp) / "design"
        report = cases.inspect(chip, receipt, source, row["workload"], row["seed"])
        for key in ("revision", "resources", "switches", "image_bytes"):
            row[key] = report[key]
        if result.exists():
            cases.compare(result, chip, report)
        else:
            shutil.copytree(chip, result)
        run = subprocess.run([probe, data, source / "pins.json", seed], cwd=chip,
                             capture_output=True, timeout=240)
        require(run.returncode == 0, ("probe", run.returncode, run.stderr[-2048:]))
        phases = json.loads(run.stdout)
        for key in ("index_ns", "indexed_route_ns"):
            require((phases[key] is not None) == (row["arm"] == "B"), "incorrect probe build")
        require(phases["edges"] >= phases["inbound"] >= report["switches"] > 0, phases)
        require(phases["configure_write_ns"] >= phases["configure_ns"] + phases["pack_write_ns"]
                and phases["pack_write_ns"] >= phases["encode_ns"] > 0, phases)
        row.update(phases)


def trial(args, programs, inputs, rows, log, part, name, window, i):
    package = PARTS[args.family][part]
    data = args.data / f"{part}-{package}"
    source = args.out / "inputs" / part / name
    if source not in inputs:
        inputs[source] = cases.stage(source, part, package, name)
    seed = SEEDS[i % 3]
    result = args.out / "products" / part / str(seed) / name / "chip"
    # Each seed sees all three positions per arm; invert the cycle in window 2.
    cycle = "ARB" if (i % 3 + window) % 2 else "ABR"
    start = (i // 3 + i % 3 + window) % 3
    order = cycle[start:] + cycle[:start]
    print(part, name, "window", window, "round", i + 1, "seed", seed, order, flush=True)
    for position, arm in enumerate(order):
        row = dict(part=part, package=package, workload=name, window=window, round=i + 1,
                   seed=seed, position=position, arm=arm, design=inputs[source])
        try:
            measure(programs[arm], source, data, result, row)
        except Exception as exc:
            row["failure"] = str(exc)
            raise
        finally:
            print(json.dumps(row, separators=(",", ":")), file=log, flush=True)
        rows.append(row)


def repeat_audit(args, programs, windows):
    # Keep this follow-up outside the original coverage and single-LUT counts.
    review = argparse.Namespace(**vars(args))
    review.out = args.out / "audit"
    review.out.mkdir()
    inputs, rows, metrics = {}, [], []
    with new_report(review.out / "rows.jsonl").open("x") as log:
        for window, cpu in enumerate(windows):
            os.sched_setaffinity(0, {cpu})
            groups = []
            for i in range(ROUNDS):
                trial(review, programs, inputs, rows, log, "hx8k", "original", window, i)
                groups.append({row["arm"]: row for row in rows[-3:]})
            metrics.append({name: paired(groups, name) for name in METRICS})
    save(review.out / "summary.json", dict(part="hx8k", workload="original", windows=metrics))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("family", choices=PARTS)
    parser.add_argument("data", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--screen-only", action="store_true", help="skip all 48 coverage cases")
    args = parser.parse_args()
    args.out.mkdir()
    args.out = args.out.resolve()
    args.data = args.data.resolve(strict=True)
    parts = list(PARTS[args.family])
    cpus = sorted(os.sched_getaffinity(0))
    require(len(cpus) >= 2, "two logical CPUs required")
    windows = [cpus[0], cpus[-1]]
    rows, inputs = [], {}
    with TemporaryDirectory() as tmp, new_report(args.out / "rows.jsonl").open("x") as log:
        programs = prepare(args, Path(tmp).resolve(), windows)
        for window, cpu in enumerate(windows):
            os.sched_setaffinity(0, {cpu})
            for part in reversed(parts) if window else parts:
                for i in range(ROUNDS):
                    trial(args, programs, inputs, rows, log, part, LUT, window, i)
            if not window and not args.screen_only:
                for part in parts:
                    for i, seed in enumerate(SEEDS):
                        for name in cases.workloads(part):
                            if name != LUT:
                                trial(args, programs, inputs, rows, log, part, name, window, i)
                        if part in cases.audit.TARGETS:
                            cases.audit.compare(args.out / "products" / part / str(seed))
        report = summarize(rows, parts, args.screen_only)
        save(args.out / "summary.json", report)
        if args.family == "ice40" and not args.screen_only:
            repeat_audit(args, programs, windows)


if __name__ == "__main__":
    main()
