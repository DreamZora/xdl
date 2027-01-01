"""Repeat only the standalone phase probe, not production or its sample counts."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from experiments.evidence_output import new_report
from experiments.stage186.benchmark.__main__ import save, version
from experiments.stage186.benchmark.cases import SEEDS, LUT, PARTS, require
from experiments.stage186.benchmark.summary import paired, ROUNDS
from experiments.stage192.placement.__main__ import DESIGNS


def measure(program, bench, device, part, name, seed, settings=None):
    pins = bench / "inputs" / part / name / "pins.json"
    chip = bench / "products" / part / str(seed) / name / "chip"
    proc = subprocess.run([program, device, pins, str(seed)], cwd=chip, timeout=240,
                          capture_output=True, text=True, env=settings)
    require(proc.returncode == 0, (program, seed, proc.returncode, proc.stderr[-2048:]))
    row = json.loads(proc.stdout)
    require(row["pnr_ns"] >= row["indexed_route_ns"] > 0, row)
    if part == "ccgm1a1" and name == LUT:
        require(row["edges"] == 7003384 and row["inbound"] == (182 if seed == 7 else 191), row)
    if settings is not None:
        row["arrays"] = [json.loads(line) for line in proc.stderr.splitlines()]
        require(len(row["arrays"]) == 2, row)
    return row


def observe(root, out, bench, device, part, cpus):
    with new_report(out / "allocations.jsonl").open("x") as log:
        for window, cpu in enumerate(cpus):
            os.sched_setaffinity(0, {cpu})
            for seed in SEEDS:
                for role in ("byte", "candidate"):
                    probe = root / role / "target/release/examples/observe"
                    for threshold in (None, 131072):
                        settings = os.environ.copy()
                        if threshold is not None:
                            settings["GLIBC_TUNABLES"] = f"glibc.malloc.mmap_threshold={threshold}"
                        row = measure(probe, bench, device, part, LUT, seed, settings)
                        sizes = [a["bytes"] for a in row["arrays"]]
                        require(sizes == [6166960, 6166960 if role == "byte" else 770872], sizes)
                        row.update(window=window, seed=seed, role=role, threshold=threshold)
                        print(json.dumps(row), file=log, flush=True)


def main(root, data, evidence, family, reference):
    bench = evidence / "bench"
    env = json.loads((bench / "environment.json").read_bytes())
    source = (root / "candidate/revision").read_text().strip()
    require(source == env["programs"]["B"]["revision"], "wrong candidate")
    part, design = DESIGNS[family]
    device = data / f"{part}-{PARTS[family][part]}"
    fields = ("configure_ns", "configure_write_ns")
    names = [LUT]
    if reference == "flat":
        out = evidence / "pages"
        fields += ("indexed_route_ns", "pnr_ns")
        names.append(design)
        restored = "src/fabric/pnr.rs"
    else:
        require(reference == "byte" and family == "gatemate", "unknown ablation")
        out = evidence / "recheck"
        restored = "src/fabric/configure.rs"
    out.mkdir()
    programs = {}
    for arm, role in (("A", reference), ("R", reference), ("B", "candidate")):
        probe = root / role / "target/release/examples/fabric_measure"
        programs[arm] = shutil.copy(probe, root / f"{reference}-{arm}")

    metrics = {name: [] for name in names}
    with new_report(out / "rows.jsonl").open("x") as log:
        for window, cpu in enumerate(env["windows"]):
            os.sched_setaffinity(0, {cpu})
            for name in (reversed(names) if window else names):
                groups = []
                for i in range(ROUNDS):
                    seed = SEEDS[i % 3]
                    cycle = "ARB" if (i % 3 + window) % 2 else "ABR"
                    offset = (i // 3 + i % 3 + window) % 3
                    group = {}
                    for arm in cycle[offset:] + cycle[:offset]:
                        row = dict(window=window, arm=arm, round=i + 1, seed=seed)
                        if reference == "flat":
                            row["design"] = name
                        try:
                            row.update(measure(programs[arm], bench, device, part, name, seed))
                        except Exception as exc:
                            row["failure"] = str(exc)
                            raise
                        finally:
                            print(json.dumps(row), file=log, flush=True)
                        group[arm] = row
                    groups.append(group)
                metrics[name].append({key: paired(groups, key) for key in fields})
    report = dict(revision=source, reference_file=restored,
                  reference=(root / reference / "revision").read_text().strip(),
                  cpu=env["cpu"], cpus=env["windows"], glibc=version("getconf", "GNU_LIBC_VERSION"))
    if reference == "byte":
        observe(root, out, bench, device, part, env["windows"])
        report["windows"] = metrics[LUT]
    else:
        report.update(part=part, workloads=metrics)
    save(out / "summary.json", report)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:4]), *sys.argv[4:])
