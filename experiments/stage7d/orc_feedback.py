"""Measure CLI startup and real session hits independently of the kernel probe."""

import argparse
from contextlib import ExitStack
import csv
from itertools import permutations
import json
import os
from pathlib import Path
import platform
import re
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from .cases import workloads
from .edits import finish, launch
from .measure import digest, run, verify, version
from .orc_measure import reference, unique_fields
from .sampling import sources
from .summary import line, ms, table

MODES = ("static", "interpreter", "orc")
ORDERS = tuple(permutations(MODES))
FIELDS = ("case", "round", "mode", "samples", "vector_sha256",
          "cli_ns", "peak_kib", "session_ns")
ROUNDS = 12
BATCH = 256


def request(case, engine):
    return (json.dumps(dict(version=1, top=str(case.sources[0]),
                            libs=list(map(str, case.sources[1:])), params=case.params,
                            sim="checked.jsonl", engine=engine)) + "\n").encode()


def expected(orc):
    if orc.count(b'"engine":"orc"') != 1:
        raise ValueError("missing ORC completion")
    return {"orc": orc, "interpreter": orc.replace(b'"engine":"orc"', b'"engine":"interpreter"')}


def exchange(process, message, trace, hit):
    start = perf_counter_ns()
    process.stdin.write(message)
    process.stdin.flush()
    raw = process.stdout.readline()
    elapsed = perf_counter_ns() - start
    # V1 frames the same compact JSONL observations as the final array in
    # the reply. Compare all bytes, including the completion and engine.
    header, sep, body = raw.partition(b',"trace":')
    if not sep or body != trace:
        raise ValueError(f"missing or incorrect V1 trace: {raw[:120]!r}")
    reply = json.loads(header + b"}", object_pairs_hook=unique_fields)
    if (reply["version"] != 1 or reply["ok"] is not True or reply["plan_reused"] is not hit
            or bool(reply["rebuilt"]) == hit or bool(reply["reused"]) != hit):
        raise ValueError(f"unexpected V1 plan or definition reuse: {reply!r}")
    return elapsed


def stop(process):
    try:
        finish(process, 0)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def trials(work, case, index, tools, want, ref, rounds):
    with ExitStack() as sessions:
        targets = {}
        for mode in MODES:
            compiler = tools["standalone" if mode == "static" else "compiler"]
            engine = "orc" if mode == "orc" else "interpreter"
            cmd = case.args(compiler) + ["--sim", "checked.jsonl", "--engine", engine,
                                         "--batch-size", str(BATCH)]
            process = launch(work, [compiler, "--session-v1"])
            sessions.callback(stop, process)
            trace = b"[" + want[engine][:-1].replace(b"\n", b",") + b"]}\n"
            call = process, request(case, engine), trace
            exchange(*call, False)  # Only time actual plan hits below.
            targets[mode] = cmd, want[engine], call
        for r in range(rounds):
            for mode in ORDERS[(index+r) % len(ORDERS)]:
                cmd, full, call = targets[mode]
                stdout, stderr, elapsed, peak = run(cmd, work)
                verify("rust", stdout, stderr, full, ref["samples"])
                yield dict(case=case.name, round=r+1, mode=mode, samples=ref["samples"],
                           vector_sha256=ref["vector_sha256"], cli_ns=elapsed,
                           peak_kib=peak, session_ns=exchange(*call, True))


def measure(path, compiler, standalone, rounds):
    cases = workloads() + workloads("extended")
    tools = dict(compiler=compiler, standalone=standalone, time_sha256=Path("/usr/bin/time"))
    meta = dict(rounds=rounds, cpus=sorted(os.sched_getaffinity(0)), batch=BATCH,
                processor=next(s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo")
                               .read_text().splitlines() if s.startswith("model name")),
                kernel=platform.release(), python=platform.python_version(),
                version=version(compiler, "--version"), time=version(tools["time_sha256"], "--version"),
                sources=sources(cases), cases={}, **{k: digest(p) for k, p in tools.items()})
    if meta["compiler"] == meta["standalone"] or version(standalone, "--version") != meta["version"]:
        raise ValueError("need distinct CLI builds of the same version")
    with TemporaryDirectory() as tmp, path.open("w", newline="") as f:
        work = Path(tmp)
        writer = csv.DictWriter(f, FIELDS, lineterminator="\n")
        writer.writeheader()
        for i, case in enumerate(cases):
            ref, orc = reference(case, work)
            meta["cases"][case.name] = ref
            writer.writerows(trials(work, case, i, tools, expected(orc), ref, rounds))
            if digest(work / "checked.jsonl") != ref["vector_sha256"]:
                raise ValueError("inputs changed during replay")
            f.flush()
            print(case.name, rounds, "rounds matched", flush=True)
    if sources(cases) != meta["sources"] or any(digest(p) != meta[k] for k, p in tools.items()):
        raise ValueError("tools or sources changed during replay")
    meta["csv_sha256"] = digest(path)
    path.with_suffix(".json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")


def read_case(reader, index, name, ref, rounds):
    groups = {mode: [] for mode in MODES}
    for r in range(rounds):
        for mode in ORDERS[(index+r) % len(ORDERS)]:
            row = next(reader, {})
            if (not row or None in row or row["case"] != name or row["round"] != str(r+1)
                    or row["mode"] != mode or row["samples"] != str(ref["samples"])
                    or row["vector_sha256"] != ref["vector_sha256"]
                    or any(not re.fullmatch("[1-9][0-9]*", row[k] or "") for k in FIELDS[-3:])):
                raise ValueError(f"{name}: invalid feedback row {r+1} {mode}")
            groups[mode].append({k: int(row[k]) for k in FIELDS[-3:]})
    return groups


def summary(path, *, source=Path):
    meta = json.loads(path.with_suffix(".json").read_text(), object_pairs_hook=unique_fields)
    cases = workloads() + workloads("extended")
    rounds = meta.get("rounds")
    if (type(rounds) is not int or rounds < ROUNDS or rounds % len(ORDERS)
            or meta.get("batch") != BATCH or meta.get("sources") != sources(cases, source=source)
            or meta.get("csv_sha256") != digest(path)
            or meta.get("compiler") == meta.get("standalone")
            or any(not re.fullmatch("[a-f0-9]{64}", meta.get(k, ""))
                   for k in ("compiler", "standalone", "time_sha256"))
            or not meta.get("cpus") or not all(meta.get(k) for k in
                                                ("processor", "kernel", "python", "version", "time"))
            or set(meta["cases"]) != {c.name for c in cases}):
        raise ValueError("check tools, sources, rounds and CSV digest")
    rows = {}
    with TemporaryDirectory() as tmp, path.open() as f:
        reader = csv.DictReader(f)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError("unexpected feedback columns")
        for i, case in enumerate(cases):
            ref, _ = reference(case, Path(tmp))
            if ref != meta["cases"][case.name]:
                raise ValueError(f"{case.name}: changed replay reference")
            rows[case.name] = read_case(reader, i, case.name, ref, rounds)
        if next(reader, None) is not None:
            raise ValueError("extra feedback row")
    table(["负载", "新进程 ms", "ORC 配对变化", "常驻命中 ms", "ORC 配对变化", "新进程峰值 MiB"])
    for name, groups in rows.items():
        def times(key):
            timings = " / ".join(f"{ms(groups[m], key):.2f}" for m in MODES)
            ratios = [a[key]/b[key] for a, b in zip(groups["orc"], groups["interpreter"], strict=True)]
            return timings, f"{median(ratios)-1:+.1%}"

        peak = " / ".join(f"{median(r['peak_kib'] for r in groups[m])/1024:.1f}" for m in MODES)
        line(name, *times("cli_ns"), *times("session_ns"), peak)
    return rows


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path)
    cli.add_argument("--standalone", type=Path)
    cli.add_argument("--rounds", type=int, default=ROUNDS)
    out = cli.add_mutually_exclusive_group(required=True)
    out.add_argument("--csv", type=Path)
    out.add_argument("--summary", type=Path)
    args = cli.parse_args()
    if args.summary:
        return summary(args.summary)
    if (not args.compiler or not args.standalone or args.csv.suffix != ".csv"
            or args.rounds < 1 or args.rounds % len(ORDERS)):
        cli.error("supply both CLI builds, a .csv file and a positive multiple of six rounds")
    tools = [p.resolve(strict=True) for p in (args.compiler, args.standalone)]
    for target in (args.csv, args.csv.with_suffix(".json")):
        if target.exists() and any(target.samefile(p) for p in tools):
            cli.error("output would overwrite a binary")
    args.csv.parent.mkdir(parents=True, exist_ok=True)
    measure(args.csv, *tools, args.rounds)
    if args.rounds >= ROUNDS:
        summary(args.csv)


if __name__ == "__main__":
    main()
