"""Measure two loader revisions on the same two GateMate packs, one arm at a time."""
from collections import Counter
import json
from math import sqrt
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import perf_counter_ns
import traceback

from experiments.evidence_output import new_report
from experiments.stage181.native import check
from experiments.stage186.benchmark.__main__ import measurement_prefix, run_cli, save, version
from experiments.stage186.benchmark.cases import FILES, SEEDS, require
from experiments.stage186.benchmark.summary import ROUNDS, paired
from experiments.stage187.gm.counter import positions
from experiments.stage197.quality.__main__ import COUNTER_ROLES, NATIVE, native_report, negative
from experiments.stage197.quality.replay import decode

BASE = "1174888b41472acfd27d274a590cb341ec9f2d2e413d65a69aaf3c0739890657"
# Device identities recorded in run 53227151553, not the previous P1 package.
METADATA = {"B": "372c1169117a01b5c37754a7eb33778a630dd40550ab102ba43433cd6f1c1738",
            "P": "9f07fe60af44f43663fcf66a9796486a3459b61b177eeffac8eec95f51ed27ee"}
SWITCHES = "3161efd108acb528ac59939a8dc2675e087fddad97e279f3387159aa56b7ae7d"
NAME = "pulse_count"
METRICS = ("check_wall_ns", "check_cpu_ns", "check_peak_kib", "wall_ns", "cpu_ns", "peak_kib")


def prepare(build, data, out, work, windows):
    revision = version("git", "rev-parse", "HEAD")
    require(revision == os.environ["GITHUB_SHA"], "unexpected checkout")
    versions, programs = {}, {}
    for arm in "ARB":
        root = build / ("candidate" if arm == "B" else "baseline")
        source = (root / "revision").read_text().strip()
        require(source == (revision if arm == "B" else BASE), ("unexpected build", arm, source))
        exe = shutil.copy(root / "target/release/xumi", work / arm)
        versions[arm] = dict(revision=source, version=version(exe, "--version"), bytes=exe.stat().st_size)
        programs[arm] = measurement_prefix(exe)
    cpu = next(line.partition(":")[2].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
               if line.startswith("model name"))
    save(out / "environment.json",
         dict(revision=revision, run=os.environ["GITHUB_RUN_ID"], programs=versions, cpu=cpu, windows=windows,
              uname=list(platform.uname()), rustc=version("rustc", "-Vv"), cargo=version("cargo", "-V"),
              python=platform.python_version(), time=version("/usr/bin/time", "--version").splitlines()[0],
              bwrap=version("bwrap", "--version"), data_sources=(data / "SOURCES").read_text(),
              packs=NATIVE, seeds=SEEDS, rounds=ROUNDS, board="not_run", resident="not_run"))
    return programs


def device_check(prefix, data, row):
    # As in run_cli, measure the producer itself, not the outer sandbox monitor.
    with NamedTemporaryFile() as usage:
        command = [*prefix, "--ro-bind", data, "/data", "--chdir", "/data", "--bind", usage.name,
                   "/usage", "/time", "-f", "%U %S %M %x", "-o", "/usage", "/xumi", "device", "check", "/data"]
        start = perf_counter_ns()
        try:
            run = subprocess.run(command, capture_output=True, timeout=240)
        except subprocess.TimeoutExpired:
            row.update(check_timed_out=True, check_wall_ns=perf_counter_ns() - start)
            raise
        row.update(check_wall_ns=perf_counter_ns() - start, check_exit=run.returncode, check_timed_out=False)
        require(run.returncode == 0, ("device check", run.returncode, run.stderr[-2048:]))
        user, system, peak, status = usage.read().split()
    row.update(check_cpu_ns=round((float(user) + float(system)) * 1e9), check_peak_kib=int(peak))
    require(int(status) == 0 and row["check_cpu_ns"] > 0 and row["check_peak_kib"] > 0, "bad check accounting")
    return run.stdout


def compare(label, expected, actual):
    if expected != actual:
        offset = next((i for i, (a, b) in enumerate(zip(expected, actual)) if a != b),
                      min(len(expected), len(actual)))
        raise ValueError(f"{label} differs at byte {offset}: "
                         f"{expected[offset:offset+8]!r} vs {actual[offset:offset+8]!r}")


def measure(prefix, data, out, work, row):
    pack, seed = row["pack"], row["seed"]
    source = out / "inputs"
    directory, revision = NATIVE[pack]
    part = data / directory
    if row["check_first"]:
        receipt = device_check(prefix, part, row)
    delivery = run_cli(prefix, source, part, work, row)
    if not row["check_first"]:
        receipt = device_check(prefix, part, row)

    device = json.loads(receipt)
    require(device["status"] == "ok" and device["revision"] == revision
            and device["part"] == "ccgm1a1" and device["package"] == "fbga324"
            and device["schema"] == (1 if pack == "B" else 2) and device["bits"] == 6_166_960
            and device["switches"] == 7_003_384 and device["wires"] == 1_825_443
            and device["sites"] == (41_320 if pack == "B" else 82_280), device)
    require(device["fabric_sha256"] == METADATA[pack] and device["data_sha256"] == {
        "device.json": METADATA[pack], "switches.bin": SWITCHES}, ("wrong device input", pack, device))
    require(device["data_sha256"] == json.loads(delivery)["data_sha256"], "different packages")
    path = out / "checks" / f"{pack}.json"
    if path.exists():
        compare(f"{pack} device receipt", path.read_bytes(), receipt)
    else:
        with new_report(path).open("xb") as f:
            f.write(receipt)

    chip = work / "design"
    pins = source / "pins.json"
    decoded = work / "decoded"
    row["recovery"] = decode(chip / "image.bit", pins, NAME, decoded)
    roles = Counter(cell["role"] for cell in positions(decoded / "decoded.txt", pins))
    require(roles == COUNTER_ROLES[pack] and sum(roles.values()) == row["recovery"]["cpe_slots"],
            ("wrong counter occupancy", roles))
    row["native"] = native_report(chip, delivery, source, dict(arm=pack, seed=seed, design=NAME))
    result = out / "products" / pack / str(seed)
    if result.exists():
        for name in (*FILES, "report.json"):
            compare(f"{pack}/{seed}/{name}", (result / "design" / name).read_bytes(),
                    (chip / name).read_bytes())
    else:
        shutil.copytree(work, result)


def package_deltas(samples):
    # Pair by actual round and seed, not by the medians of different runs.
    rows = []
    for window, (original, sampled) in enumerate(zip(samples["B"], samples["P"], strict=True), 1):
        require(len(original) == len(sampled) == ROUNDS, "incomplete package comparison")
        for i, (before, after) in enumerate(zip(original, sampled, strict=True), 1):
            seed = SEEDS[(i - 1) % len(SEEDS)]
            for label, trial in (("B", before), ("P", after)):
                require(set(trial) == set("ARB") and all(
                    (r["pack"], r["window"], r["round"], r["seed"], r["arm"]) ==
                    (label, window, i, seed, arm) for arm, r in trial.items()), "unpaired package trial")
            baseline, candidate = {}, {}
            for metric in METRICS:
                baseline[metric] = (sqrt(after["A"][metric] * after["R"][metric])
                                    - sqrt(before["A"][metric] * before["R"][metric]))
                candidate[metric] = after["B"][metric] - before["B"][metric]
            rows.append(dict(window=window, round=i, seed=seed, baseline=baseline, candidate=candidate))
    return rows


def summarize(samples):
    result = {}
    for pack, windows in samples.items():
        metrics = [{name: paired(trials, name) for name in METRICS} for trials in windows]
        result[pack] = dict(windows=metrics,
                            improved=[k for k in METRICS if all(w[k]["improved"] for w in metrics)],
                            investigate=[k for k in METRICS if all(w[k]["regression"] for w in metrics)])
    return result


def schedule():
    for window in range(2):
        for i in range(ROUNDS):
            # For each seed every arm sees all three positions. Reverse the cycle in window two.
            cycle = "ARB" if (i % 3 + window) % 2 else "ABR"
            start = (i // 3 + i % 3 + window) % 3
            order = cycle[start:] + cycle[:start]
            check_first = (i + window) % 2 == 0
            for pack in NATIVE if check_first else reversed(NATIVE):
                yield window, order, dict(pack=pack, window=window + 1, round=i + 1, seed=SEEDS[i % 3],
                                          design=[f"{NAME}.toml"], check_first=check_first)


def main():
    build, data, out = (Path(p).resolve() for p in sys.argv[1:])
    out.mkdir()
    (out / "checks").mkdir()
    (out / "inputs").mkdir()
    check.fixture(NAME, out / "inputs")
    cpus = sorted(os.sched_getaffinity(0))
    require(len(cpus) >= 2 and ROUNDS == 9 and SEEDS == (1, 7, 41), "two CPUs and nine rounds required")
    windows = [cpus[0], cpus[-1]]
    samples = {pack: [[], []] for pack in NATIVE}
    failures = 0
    with TemporaryDirectory() as tmp, new_report(out / "rows.jsonl").open("x") as log:
        programs = prepare(build, data, out, Path(tmp).resolve(), windows)
        try:
            for window, order, spec in schedule():
                os.sched_setaffinity(0, {windows[window]})
                print(spec, order, flush=True)
                trial = {}
                for position, arm in enumerate(order):
                    row = dict(spec, position=position, arm=arm)
                    with TemporaryDirectory(dir=tmp) as scratch:
                        try:
                            measure(programs[arm], data, out, Path(scratch), row)
                        except Exception as exc:
                            row["failure"] = repr(exc)
                            failures += 1
                            if not (out / "failure").exists():
                                dest = shutil.copytree(scratch, out / "failure",
                                                       ignore=shutil.ignore_patterns("*.vvp"))
                                (dest / "error.log").write_text(traceback.format_exc())
                    print(json.dumps(row, separators=(",", ":")), file=log, flush=True)
                    trial[arm] = row
                samples[spec["pack"]][window].append(trial)
        finally:
            os.sched_setaffinity(0, cpus)
    require(not failures, f"{failures} failed trials; see rows.jsonl and failure/error.log")
    images = {pack: out / "products" / pack / "1/design/image.bit" for pack in NATIVE}
    with TemporaryDirectory() as tmp:
        faults = negative(Path(tmp), images, out / "inputs/pins.json")
        save(out / "faults.json", faults)
    for pack in NATIVE:
        fault = faults[pack]
        require("after 1: expected 1, got 2" in fault["swapped"]
                and fault["recovery"] == "PASS samples=24" and fault["crc"] == "rejected",
                ("incorrect failure or restoration", pack, fault))
    save(out / "package-deltas.json", package_deltas(samples))
    save(out / "summary.json", summarize(samples))


if __name__ == "__main__":
    main()
