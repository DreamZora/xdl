"""Run paired cold processes and receive every trace of four same-input replays."""

import argparse
import csv
import json
import os
from pathlib import Path
import platform
import re
from statistics import median
from tempfile import TemporaryDirectory

from .cases import workloads
from .engine_cases import ENGINES, lengths, series
from .measure import compare, digest, run, version
from .orc_measure import COMMON, JIT, unique_fields
from .sampling import sources
from .summary import line, table

ROUNDS = 8
REPEATS = 4
SHORT_ROUNDS = 102
TOP = ("samples", "repeats", "nodes", *COMMON, "prepare_ns", *JIT)
PARTS = ("init_ns", "kernel_ns", "convert_ns", "check_ns", "encode_ns", "write_ns")
TIMINGS = (*PARTS, "total_ns", "encoded_bytes")
COLUMNS = ("case", "round", "first", "engine", "vector_sha256", "llvm",
           *TOP, "elapsed_ns", "peak_kib")
FIELDS = (*COLUMNS, *(f"run{i+1}_{k}" for i in range(REPEATS) for k in ("reused", *TIMINGS)))


def trial(probe, work, engine, expected):
    out, err, elapsed, peak = run([probe, "case.json", "checked.jsonl", engine, str(REPEATS)], work)
    # Receive and independently verify every full trace, including the engine
    # in each trailer. The probe's own per-pin checks are inside the timer.
    compare(out, expected * REPEATS)
    raw = json.loads(err, object_pairs_hook=unique_fields)
    if (len(err.splitlines()) != 1 or not isinstance(raw, dict)
            or raw.keys() != {"engine", "llvm", "instrumented", "runs", *TOP}
            or raw.pop("instrumented") is not False or raw["engine"] != engine):
        raise ValueError("unexpected or instrumented reuse probe")
    return dict(raw, elapsed_ns=elapsed, peak_kib=peak)


def check(row, samples, sha, size, nodes, llvm):
    """The LLVM phases are nested in the first init. Packing is in the first total."""
    label = f"{row['case']}[{samples}] {row['engine']} round {row['round']}"
    native = row["engine"] == "orc"
    if (not isinstance(llvm, str) or not re.fullmatch(r"21\.\d+\.\d+\S*", llvm)
            or row["engine"] not in ENGINES or row["llvm"] != llvm or row["vector_sha256"] != sha
            or row["samples"] != samples or row["repeats"] != REPEATS
            or (nodes is not None and row["nodes"] != nodes)
            or any(type(row[k]) is not int for k in (*TOP, "elapsed_ns", "peak_kib"))
            or min(row[k] for k in (*COMMON, "nodes", "elapsed_ns", "peak_kib")) <= 0
            or any(row[k] <= 0 if native else row[k] != 0 for k in (*JIT, "prepare_ns"))
            or not isinstance(row["runs"], list) or len(row["runs"]) != REPEATS):
        raise ValueError(f"{label}: inconsistent model, input or initialization")

    for i, step in enumerate(row["runs"]):
        if (not isinstance(step, dict) or step.keys() != {"reused", *TIMINGS}
                or step["reused"] is not (i > 0) or step["encoded_bytes"] != size
                or any(type(step[k]) is not int for k in TIMINGS)
                or any(step[k] <= 0 for k in TIMINGS if k not in ("convert_ns", "init_ns"))
                or step["init_ns"] < (0 if i else 1)
                or (step["convert_ns"] <= 0 if native else step["convert_ns"] != 0)
                or sum(step[k] for k in PARTS) + (0 if i else row["prepare_ns"]) > step["total_ns"]):
            raise ValueError(f"{label}: invalid replay {i+1}")
    steps = row["runs"]
    if (sum(row[k] for k in JIT) > steps[0]["init_ns"]
            or sum(row[k] for k in COMMON) + sum(s["total_ns"] for s in steps) > row["elapsed_ns"]):
        raise ValueError(f"{label}: overlapping timings")
    return row | dict(cold_ns=steps[0]["total_ns"],
                      warm_ns=sum(s["total_ns"] for s in steps[1:]) / (REPEATS-1))


def write_row(writer, row):
    data = {k: row[k] for k in COLUMNS}
    for i, step in enumerate(row["runs"], 1):
        data[f"run{i}_reused"] = int(step["reused"])
        data.update({f"run{i}_{k}": step[k] for k in TIMINGS})
    writer.writerow(data)


def read_row(reader, case, number, first, engine):
    data = next(reader, None)
    if (not data or None in data or data["case"] != case or data["round"] != str(number)
            or data["first"] != first or data["engine"] != engine):
        raise ValueError(f"{case} round {number}: missing or reordered {engine} measurement")

    def integer(name):
        if not re.fullmatch(r"0|[1-9][0-9]*", data[name] or ""):
            raise ValueError(f"invalid measurement {name}")
        return int(data[name])

    row = {k: data[k] for k in COLUMNS}
    row.update({k: integer(k) for k in ("round", *TOP, "elapsed_ns", "peak_kib")})
    row["runs"] = []
    for i in range(1, REPEATS+1):
        hit = integer(f"run{i}_reused")
        if hit > 1:
            raise ValueError("invalid plan hit")
        row["runs"].append(dict(reused=bool(hit), **{k: integer(f"run{i}_{k}") for k in TIMINGS}))
    return row


def pairs(start, rounds):
    for r in range(rounds):
        order = ENGINES if (start+r) % 2 == 0 else ENGINES[::-1]
        for engine in order:
            yield r+1, order[0], engine


def inventory(cases, work, extended=False):
    for i, case in enumerate(cases):
        streams = zip(lengths(case, extended), series(case, work, extended), strict=True)
        for j, (n, (samples, sha, expected)) in enumerate(streams):
            if samples != n or digest(work / "checked.jsonl") != sha:
                raise ValueError(f"{case.name}: inconsistent input {n}")
            yield case.name, samples, sha, expected, i+j


def reference(samples, sha, expected):
    return dict(samples=samples, vector_sha256=sha,
                encoded_bytes={engine: len(expected[engine]) for engine in ENGINES})


def selected(cases, work, short_only, extended):
    if extended and short_only:
        raise ValueError("different length schedules")
    if extended:
        cases = [case for case in cases if case.name in ("counter", "fifo2", "pair")]
    for item in inventory(cases, work, extended):
        if not short_only or item[1] == 2:
            yield item


def measure(path, probe, rounds, short_only=False, extended=False):
    cases = workloads() + workloads("extended")
    processor = next(s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
                     if s.startswith("model name"))
    tools = dict(probe=probe, time_sha256=Path("/usr/bin/time"))
    meta = dict(rounds=rounds, repeats=REPEATS, cpus=sorted(os.sched_getaffinity(0)), processor=processor,
                kernel=platform.release(), python=platform.python_version(), instrumented=False,
                time=version(tools["time_sha256"], "--version"), sources=sources(cases),
                cases={c.name: [] for c in cases}, **{k: digest(p) for k, p in tools.items()})
    if extended:
        meta["extended"] = True
    if short_only:
        meta["short_only"] = True
    with TemporaryDirectory() as tmp, path.open("w", newline="") as f:
        work = Path(tmp)
        writer = csv.DictWriter(f, FIELDS, lineterminator="\n")
        writer.writeheader()
        nodes = {}
        for name, n, sha, expected, start in selected(cases, work, short_only, extended):
            meta["cases"][name].append(reference(n, sha, expected))
            manifest = digest(work / "case.json")
            for number, first, engine in pairs(start, rounds):
                raw = trial(probe, work, engine, expected[engine])
                row = dict(case=name, round=number, first=first, vector_sha256=sha, **raw)
                check(row, n, sha, len(expected[engine]), nodes.setdefault(name, row["nodes"]),
                      meta.setdefault("llvm", row["llvm"]))
                write_row(writer, row)
            if digest(work / "checked.jsonl") != sha or digest(work / "case.json") != manifest:
                raise ValueError(f"{name}: input changed during replay")
            f.flush()
            print(name, n, rounds, "pairs matched", flush=True)
    if sources(cases) != meta["sources"] or any(digest(p) != meta[k] for k, p in tools.items()):
        raise ValueError("changed sources or tools")
    meta["csv_sha256"] = digest(path)
    path.with_suffix(".json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")


def validate(path, *, source=Path):
    meta = json.loads(path.with_suffix(".json").read_text(), object_pairs_hook=unique_fields)
    if not isinstance(meta, dict):
        raise ValueError("missing packed measurement metadata")
    cases = workloads() + workloads("extended")
    rounds, cpus = meta.get("rounds"), meta.get("cpus")
    extended = meta.get("extended", False)
    short_only = meta.get("short_only", False)
    minimum = SHORT_ROUNDS if short_only else ROUNDS
    if (type(extended) is not bool or type(short_only) is not bool
            or type(rounds) is not int or rounds < minimum or rounds % 2
            or type(meta.get("repeats")) is not int or meta["repeats"] != REPEATS
            or not isinstance(cpus, list) or not cpus or any(type(c) is not int or c < 0 for c in cpus)
            or sorted(set(cpus)) != cpus or meta.get("instrumented") is not False
            or any(not isinstance(meta.get(k), str) or not meta[k].strip()
                   for k in ("processor", "kernel", "python", "time", "llvm"))
            or any(not isinstance(meta.get(k), str) or not re.fullmatch("[a-f0-9]{64}", meta[k])
                   for k in ("probe", "time_sha256"))
            or meta.get("csv_sha256") != digest(path) or meta.get("sources") != sources(cases, source=source)):
        raise ValueError("inconsistent rounds, builds, source inventory or digest")
    refs = {case.name: [] for case in cases}
    groups, nodes = {}, {}
    with path.open(newline="") as f, TemporaryDirectory() as tmp:
        reader = csv.DictReader(f)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError("unexpected packed measurement columns")
        for name, n, sha, expected, start in selected(cases, Path(tmp), short_only, extended):
            refs[name].append(reference(n, sha, expected))
            groups[name, n] = {e: [] for e in ENGINES}
            for number, first, engine in pairs(start, rounds):
                row = read_row(reader, name, number, first, engine)
                groups[name, n][engine].append(check(
                    row, n, sha, len(expected[engine]), nodes.setdefault(name, row["nodes"]), meta["llvm"]))
        if next(reader, None) is not None or meta.get("cases") != refs:
            raise ValueError("extra packed measurements or changed reference")
    return groups


def summary(path):
    groups = validate(path)
    table(["负载", "样本", "四遍进程 ms", "配对变化", "首次调用 ms", "后三遍均值 ms",
           "配对变化", "峰值 MiB"])
    for (name, n), rows in groups.items():
        def pair(key):
            return " / ".join(f"{median(s[key] for s in rows[e])/1e6:.3f}" for e in ENGINES)

        def change(key):
            ratios = [b[key]/a[key] for a, b in zip(rows["interpreter"], rows["orc"], strict=True)]
            return f"{median(ratios)-1:+.1%}"

        peak = " / ".join(f"{median(r['peak_kib'] for r in rows[e])/1024:.1f}" for e in ENGINES)
        line(name, n, pair("elapsed_ns"), change("elapsed_ns"), pair("cold_ns"),
             pair("warm_ns"), change("warm_ns"), peak)
    return groups


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--probe", type=Path)
    cli.add_argument("--rounds", type=int)
    schedule = cli.add_mutually_exclusive_group()
    schedule.add_argument("--extended", action="store_true", help="repeat 2N and measure 4N on selected cases")
    schedule.add_argument("--short-only", action="store_true", help="repeat the two-sample P95 check")
    out = cli.add_mutually_exclusive_group(required=True)
    out.add_argument("--csv", type=Path)
    out.add_argument("--summary", type=Path)
    args = cli.parse_args()
    if args.summary:
        return summary(args.summary)
    minimum = SHORT_ROUNDS if args.short_only else ROUNDS
    if args.rounds is None:
        args.rounds = minimum
    if not args.probe or args.rounds <= 0 or args.rounds % 2 or args.csv.suffix != ".csv":
        cli.error("supply a release probe, a positive even round count and a .csv path")
    probe = args.probe.resolve(strict=True)
    for target in (args.csv, args.csv.with_suffix(".json")):
        if target.exists() and target.samefile(probe):
            cli.error("output would overwrite a binary")
    args.csv.parent.mkdir(parents=True, exist_ok=True)
    measure(args.csv, probe, args.rounds, args.short_only, args.extended)
    if args.rounds >= minimum:
        summary(args.csv)
    else:
        print(f"smoke only, formal report requires at least {minimum} pairs per length")


if __name__ == "__main__":
    main()
