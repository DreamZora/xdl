"""Archive paired, in-process ORC edits and audit the complete sequence offline."""

import argparse
import csv
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import platform
import re
from statistics import median
import subprocess

from .measure import digest
from .orc_measure import ROUNDS, unique_fields
from .summary import line, table

# Successful edits always reach exactly four definitions. A rejected build
# has no snapshot, so reporting zero rebuilt or a cache hit would be misleading.
REBUILT = dict(initial=4, unchanged=0, parameter=3, comment=3, leaf=3,
               other=2, timing=0, error=None, repair=0)
FILES = ("examples/orc_edits.rs", "examples/orc_edits/scenario.rs",
         "examples/counter/next.xum", "examples/hierarchy/Lane.xum")
TIMES = ("build_ns", "plan_ns", "orc_ns", "prepare_ns", "replay_ns", "check_ns", "total_ns")
FIELDS = ("round", "edit", "first", "mode", "outcome", "rebuilt", "reused",
          "timing_rebound", "plan_reused", "samples", *TIMES)


def sources():
    return {name: digest(Path(name)) for name in FILES}


def expected(edit, mode):
    if edit == "error":
        return ("E_NAME", "", "", "", "", "0")
    count = 4 if mode == "cold" else REBUILT[edit]
    return ("ok", str(count), str(4-count), str(count > 0 or edit == "timing").lower(),
            str(count == 0).lower(), "128")


def validate(data, rounds):
    rows = csv.reader(StringIO(data.decode("ascii"), newline=""), strict=True)
    if tuple(next(rows, ())) != FIELDS:
        raise ValueError("unexpected edit measurement columns")
    groups = {edit: {"cold": [], "warm": []} for edit in REBUILT}
    for r in range(1, rounds+1):
        for i, edit in enumerate(REBUILT):
            order = ("cold", "warm") if (r+i) % 2 else ("warm", "cold")
            for mode in order:
                where = f"round {r} {edit} {mode}"
                row = next(rows, ())
                if len(row) != len(FIELDS):
                    raise ValueError(f"{where}: missing row or wrong field count")
                prefix = (str(r), edit, order[0], mode, *expected(edit, mode))
                for name, value, want in zip(FIELDS, row, prefix):
                    if value != want:
                        raise ValueError(f"{where}: {name} expected {want!r}, got {value!r}")
                times = {}
                for name, value in zip(TIMES, row[len(prefix):]):
                    skipped = edit == "error" and name not in ("build_ns", "total_ns")
                    if not re.fullmatch("0" if skipped else "[1-9][0-9]*", value):
                        raise ValueError(f"{where}: invalid {name} {value!r}")
                    times[name] = int(value)
                if sum(times[k] for k in TIMES[:-1]) != times["total_ns"]:
                    raise ValueError(f"{where}: total_ns does not match phase sum")
                groups[edit][mode].append(times)
    if next(rows, None) is not None:
        raise ValueError("unexpected extra edit measurements")
    return groups


def measure(path, probe, rounds):
    processor = next(s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
                     if s.startswith("model name"))
    meta = dict(rounds=rounds, probe=digest(probe), sources=sources(), processor=processor,
                cpus=sorted(os.sched_getaffinity(0)), kernel=platform.release(),
                python=platform.python_version())
    result = subprocess.run([probe, "--rounds", str(rounds)], capture_output=True, timeout=120)
    if result.returncode or result.stderr:
        raise RuntimeError(f"edit probe exited {result.returncode}: {result.stderr[:1500]!r}")
    validate(result.stdout, rounds)
    if meta["probe"] != digest(probe) or meta["sources"] != sources():
        raise ValueError("probe or edit sources changed during measurement")
    meta["csv_sha256"] = sha256(result.stdout).hexdigest()
    path.write_bytes(result.stdout)
    path.with_suffix(".json").write_text(json.dumps(meta, sort_keys=True, indent=2) + "\n")


def report(groups):
    table(["编辑", "常驻重建 / 复用", "时序重绑", "整图命中",
           "构建 µs", "计划 µs", "ORC µs", "打包 µs", "重放 µs", "核对 µs", "合计 µs", "配对变化"])
    for edit, runs in groups.items():
        cold, warm = runs["cold"], runs["warm"]

        def pair(k):
            if edit == "error" and k not in ("build_ns", "total_ns"):
                return "—"
            return " / ".join(f"{median(row[k] for row in rows)/1000:.3f}" for rows in (cold, warm))

        outcome, rebuilt, reused, rebound, hit, _ = expected(edit, "warm")
        flag = {"true": "是", "false": "否", "": "—"}
        change = median(w["total_ns"]/c["total_ns"] for c, w in zip(cold, warm)) - 1
        line(edit, f"{rebuilt} / {reused}" if rebuilt else outcome, flag[rebound], flag[hit],
             *(pair(k) for k in TIMES), f"{change:+.1%}")


def summary(path):
    meta = json.loads(path.with_suffix(".json").read_text(), object_pairs_hook=unique_fields)
    if not isinstance(meta, dict):
        raise ValueError("missing edit metadata")
    rounds, cpus = meta.get("rounds"), meta.get("cpus")
    data = path.read_bytes()
    if (type(rounds) is not int or rounds < ROUNDS or rounds % 2
            or not isinstance(cpus, list) or not cpus or any(type(c) is not int or c < 0 for c in cpus)
            or sorted(set(cpus)) != cpus or not isinstance(meta.get("probe"), str)
            or not re.fullmatch("[a-f0-9]{64}", meta["probe"])
            or any(not isinstance(meta.get(k), str) or not meta[k].strip()
                   for k in ("kernel", "processor", "python"))
            or meta.get("sources") != sources() or meta.get("csv_sha256") != sha256(data).hexdigest()):
        raise ValueError("incomplete rounds, invalid metadata, changed sources or CSV digest")
    groups = validate(data, rounds)
    report(groups)
    return groups


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--probe", type=Path)
    cli.add_argument("--rounds", type=int, default=ROUNDS)
    out = cli.add_mutually_exclusive_group(required=True)
    out.add_argument("--csv", type=Path)
    out.add_argument("--summary", type=Path)
    args = cli.parse_args()
    if args.summary:
        return summary(args.summary)
    if not args.probe or args.rounds <= 0 or args.rounds % 2 or args.csv.suffix != ".csv":
        cli.error("ORC edit probe, positive even rounds and .csv output required")
    probe = args.probe.resolve(strict=True)
    for target in (args.csv, args.csv.with_suffix(".json")):
        if target.exists() and target.samefile(probe):
            cli.error("output would overwrite the edit probe")
    measure(args.csv, probe, args.rounds)
    if args.rounds >= ROUNDS:
        summary(args.csv)
    else:
        print(f"smoke only, formal report requires at least {ROUNDS} pairs per edit")


if __name__ == "__main__":
    main()
