"""Repeat only the standalone phase probe, not production or its sample counts."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from experiments.evidence_output import new_report
from experiments.stage186.benchmark.__main__ import save, version
from experiments.stage186.benchmark.cases import SEEDS, LUT, require
from experiments.stage186.benchmark.summary import paired, ROUNDS


def main(root, data, evidence):
    bench = evidence / "bench"
    out = evidence / "recheck"
    out.mkdir()
    env = json.loads((bench / "environment.json").read_bytes())
    source = (root / "candidate/revision").read_text().strip()
    require(source == env["programs"]["B"]["revision"], "wrong candidate")
    programs = {}
    for arm, role in (("A", "byte"), ("R", "byte"), ("B", "candidate")):
        directory = root / role / "target/release/examples"
        programs[arm] = shutil.copy(directory / "fabric_measure", root / arm)
    device = data / "ccgm1a1-fbga324"
    pins = bench / "inputs/ccgm1a1" / LUT / "pins.json"

    def run(program, seed, settings=None):
        chip = bench / "products/ccgm1a1" / str(seed) / LUT / "chip"
        proc = subprocess.run([program, device, pins, str(seed)], cwd=chip, timeout=240,
                              capture_output=True, text=True, env=settings)
        require(proc.returncode == 0, (program, seed, proc.returncode, proc.stderr[-2048:]))
        row = json.loads(proc.stdout)
        require(row["edges"] == 7003384 and row["inbound"] == (182 if seed == 7 else 191), row)
        if settings is not None:
            row["arrays"] = [json.loads(line) for line in proc.stderr.splitlines()]
            require(len(row["arrays"]) == 2, row)
        return row

    windows = []
    with new_report(out / "rows.jsonl").open("x") as log:
        for window, cpu in enumerate(env["windows"]):
            os.sched_setaffinity(0, {cpu})
            groups = []
            for i in range(ROUNDS):
                seed = SEEDS[i % 3]
                cycle = "ARB" if (i % 3 + window) % 2 else "ABR"
                offset = (i // 3 + i % 3 + window) % 3
                group = {}
                for arm in cycle[offset:] + cycle[:offset]:
                    row = dict(window=window, arm=arm, round=i + 1, seed=seed)
                    try:
                        row.update(run(programs[arm], seed))
                    except Exception as exc:
                        row["failure"] = str(exc)
                        raise
                    finally:
                        print(json.dumps(row), file=log, flush=True)
                    group[arm] = row
                groups.append(group)
            windows.append({k: paired(groups, k) for k in ("configure_ns", "configure_write_ns")})
    with new_report(out / "allocations.jsonl").open("x") as log:
        for window, cpu in enumerate(env["windows"]):
            os.sched_setaffinity(0, {cpu})
            for seed in SEEDS:
                for role in ("byte", "candidate"):
                    probe = root / role / "target/release/examples/observe"
                    for threshold in (None, 131072):
                        settings = os.environ.copy()
                        if threshold is not None:
                            settings["GLIBC_TUNABLES"] = f"glibc.malloc.mmap_threshold={threshold}"
                        row = run(probe, seed, settings)
                        sizes = [a["bytes"] for a in row["arrays"]]
                        require(sizes == [6166960, 6166960 if role == "byte" else 770872], sizes)
                        row.update(window=window, seed=seed, role=role, threshold=threshold)
                        print(json.dumps(row), file=log, flush=True)
    save(out / "summary.json", dict(revision=source, reference_file="src/fabric/configure.rs",
         reference=(root / "byte/revision").read_text().strip(), glibc=version("getconf", "GNU_LIBC_VERSION"),
         cpu=env["cpu"], cpus=env["windows"], windows=windows))


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
