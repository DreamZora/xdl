"""Pair real CLI deliveries and post-delivery PIR probes on the same worker."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report
from experiments.stage186.benchmark import cases
from experiments.stage186.benchmark.__main__ import measurement_prefix, run_cli, save, version
from experiments.stage186.benchmark.cases import LUT, PARTS, SEEDS, require
from experiments.stage186.benchmark.summary import ROUNDS, paired
from experiments.stage192.placement.__main__ import DESIGNS

BASE = "30ade7c0e9d169740f7ffd2a351a1bdc91e5180bd12745a6abd496e681257173"
METRICS = ("configure_write_ns", "configure_ns", "encode_ns", "pack_write_ns",
           "wall_ns", "cpu_ns", "peak_kib")


def prepare(root, bench, out, work, family):
    # The earlier bench and this pass share the actual host, two CPUs and
    # input files. Replace program identities, not the archived environment.
    env = json.loads((bench / "environment.json").read_bytes())
    revision = version("git", "rev-parse", "HEAD")
    cpus = sorted(os.sched_getaffinity(0))
    require(env["family"] == family and env["programs"]["B"]["revision"] == revision
            and env["windows"] == [cpus[0], cpus[-1]] and len(cpus) >= 2
            and not env["screen_only"] and env["rounds"] == ROUNDS and tuple(env["seeds"]) == SEEDS,
            "incomplete or unrelated preceding benchmark")
    programs, versions = {}, {}
    for arm in "ARB":
        build = root / ("candidate" if arm == "B" else "unpacked")
        actual = (build / "revision").read_text().strip()
        require(actual == (revision if arm == "B" else BASE), ("wrong build", arm, actual))
        release = build / "target/release"
        cli = shutil.copy(release / "xumi", work / arm)
        probe = shutil.copy(release / "examples/pir_transfer", work / f"{arm}-probe")
        programs[arm] = measurement_prefix(cli), probe
        versions[arm] = dict(revision=actual, version=version(cli, "--version"),
                             executable_bytes=cli.stat().st_size, probe_bytes=probe.stat().st_size)
    env.update(programs=versions, run=os.environ["GITHUB_RUN_ID"], probe="pir_transfer")
    save(out / "environment.json", env)
    return programs, env["windows"]


def measure(program, source, device, reference, row):
    prefix, probe = program
    with TemporaryDirectory() as tmp:
        receipt = run_cli(prefix, source, device, tmp, row)
        chip = Path(tmp) / "design"
        report = cases.inspect(chip, receipt, source, row["workload"], row["seed"])
        cases.compare(reference, chip, report)
        for key in ("revision", "resources", "switches", "image_bytes"):
            row[key] = report[key]
        run = subprocess.run([probe, device, source / "pins.json", str(row["seed"])], cwd=chip,
                             capture_output=True, timeout=240)
        require(run.returncode == 0, ("probe", run.returncode, run.stderr[-2048:]))
        phases = json.loads(run.stdout)
        require(phases["byte_replay"] == "matched" and phases["configuration_bits"] > 0, phases)
        require(phases["configure_write_ns"] == phases["configure_ns"] + phases["pack_write_ns"]
                and phases["configure_ns"] > 0 and phases["pack_write_ns"] >= phases["encode_ns"] > 0,
                phases)
        row.update(phases)


def main(root, data, evidence, family):
    out = evidence / "packed"
    out.mkdir()
    bench = evidence / "bench"
    part, workload = DESIGNS[family]
    package = PARTS[family][part]
    device = data / f"{part}-{package}"
    designs = {name: cases.stage(out / "inputs" / name, part, package, name)
               for name in (LUT, workload)}
    metrics = {name: [] for name in designs}
    with TemporaryDirectory() as tmp, new_report(out / "rows.jsonl").open("x") as log:
        programs, cpus = prepare(root, bench, out, Path(tmp), family)
        for window, cpu in enumerate(cpus):
            os.sched_setaffinity(0, {cpu})
            for name in reversed(designs) if window else designs:
                trials = []
                for i in range(ROUNDS):
                    seed = SEEDS[i % 3]
                    cycle = "ARB" if (i % 3 + window) % 2 else "ABR"
                    start = (i // 3 + i % 3 + window) % 3
                    trial = {}
                    reference = bench / "products" / part / str(seed) / name / "chip"
                    for position, arm in enumerate(cycle[start:] + cycle[:start]):
                        row = dict(part=part, package=package, workload=name, window=window,
                                   round=i + 1, seed=seed, position=position, arm=arm, design=designs[name])
                        try:
                            measure(programs[arm], out / "inputs" / name, device, reference, row)
                        except Exception as exc:
                            row["failure"] = str(exc)
                            raise
                        finally:
                            print(json.dumps(row, separators=(",", ":")), file=log, flush=True)
                        trial[arm] = row
                    trials.append(trial)
                results = {key: paired(trials, key) for key in METRICS}
                metrics[name].append(results)
                for key in ("configure_write_ns", "wall_ns", "peak_kib"):
                    print(part, name, window, key, f"change {results[key]['change']:+.2%}",
                          f"noise {results[key]['noise']:.2%}", flush=True)
    summary = {}
    for name, windows in metrics.items():
        investigate = [key for key in ("wall_ns", "peak_kib") if all(w[key]["regression"] for w in windows)]
        summary[name] = dict(windows=windows, investigate=investigate,
                             delivery_improved=all(w["configure_write_ns"]["improved"] for w in windows))
    save(out / "summary.json", dict(part=part, workloads=summary, samples=2 * ROUNDS * 3 * len(designs)))


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:4]), sys.argv[4])
