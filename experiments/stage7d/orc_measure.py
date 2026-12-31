"""Pair interpreter and ORC replays in fresh processes on the frozen 7d traces."""

import argparse
import csv
import json
import os
from pathlib import Path
import platform
import re
from statistics import median
import subprocess
from tempfile import TemporaryDirectory

from ..orc.measure import completion, encoded
from .cases import prepare, workloads
from .measure import digest, run, verify, version
from .sampling import CASES, sources
from .summary import line, ms, table

ROUNDS = 10
ENGINES = ("interpreter", "orc")
JIT = ("lower_ns", "parse_ns", "optimize_ns", "compile_ns")
COMMON = ("build_ns", "model_ns", "decode_ns")
INTERPRETER = ("interpreter_ns", "interpreter_kernel_ns", "interpreter_check_ns",
               "interpreter_encode_ns")
FIRST = ("orc_ns", "prepare_ns", "first_ns", "convert_ns", "check_ns", "encode_ns")
REPEAT = ("reuse_ns", "repeat_ns", "repeat_convert_ns", "repeat_check_ns", "repeat_encode_ns")
SEGMENTS = (*COMMON, *INTERPRETER, *FIRST, *REPEAT)
COUNTS = ("samples", "encoded_bytes", "orc_encoded_bytes")
METRICS = (*COUNTS, "nodes", *SEGMENTS, *JIT)
NUMERIC = (*METRICS, "elapsed_ns", "peak_kib")
FIELDS = ("case", "round", "first", "vector_sha256", "llvm", *NUMERIC)


def totals(row):
    """Sum each pair before aggregating. JIT phases are already inside orc_ns."""
    common = sum(row[k] for k in COMMON)
    interp = sum(row[k] for k in INTERPRETER)
    first = sum(row[k] for k in FIRST)
    repeat = sum(row[k] for k in REPEAT)
    # The probe decodes and packs once. Charge these observed costs again only
    # when estimating replay with fresh inputs on the same elaborated model.
    return dict(interpreter_total_ns=common + interp, orc_total_ns=common + first,
                interpreter_replay_ns=row["decode_ns"] + interp,
                orc_replay_ns=row["decode_ns"] + row["prepare_ns"] + repeat,
                interpreter_decoded_ns=interp, orc_packed_ns=repeat)


def reference(case, work):
    n, rust, _, sha = prepare(case, work)
    trailer = completion("interpreter", n)
    if not rust.endswith(trailer):
        raise ValueError(f"{case.name}: missing independent completion")
    observations = rust.removesuffix(trailer)
    trailers = {e: encoded(dict(engine=e, status="ok", checked=n, samples=n)) for e in ENGINES}
    ref = dict(samples=n, vector_sha256=sha, params=case.params,
               encoded_bytes=len(observations) + len(trailers["interpreter"]),
               orc_encoded_bytes=len(observations) + len(trailers["orc"]),
               sources=[str(p.relative_to(Path.cwd())) for p in case.sources])
    return ref, observations + trailers["orc"]


def validate(row, ref, first, llvm, nodes):
    if (row["first"] != first or row["llvm"] != llvm or not re.fullmatch(r"21\.\d+\.\d+\S*", llvm)
            or any(row[k] != ref[k] for k in (*COUNTS, "vector_sha256"))
            or (nodes is not None and row["nodes"] != nodes)
            or any(type(row[k]) is not int or row[k] <= 0 for k in NUMERIC)
            or sum(row[k] for k in JIT) > row["orc_ns"]
            or sum(row[k] for k in SEGMENTS) > row["elapsed_ns"]):
        raise ValueError(f"{row['case']} round {row['round']}: inconsistent probe or accounting")


def unique_fields(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate measurement field")
    return result


def trial(probe, work, first):
    cmd = [probe, "case.json", "checked.jsonl"]
    if first == "orc":
        cmd.append("--reverse")
    data, err, elapsed, peak = run(cmd, work)
    raw = json.loads(data, object_pairs_hook=unique_fields)
    if (err or len(data.splitlines()) != 1 or not isinstance(raw, dict)
            or raw.keys() != {"first", "llvm", "instrumented", *METRICS}
            or raw.pop("instrumented") is not False or not isinstance(raw["llvm"], str)):
        raise ValueError(f"expected a single uninstrumented probe result, got {data!r} {err!r}")
    return dict(raw, elapsed_ns=elapsed, peak_kib=peak)


def measure(path, compiler, probe, rounds):
    cases = workloads() + workloads("extended")
    processor = next(s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
                     if s.startswith("model name"))
    tools = dict(compiler=compiler, probe=probe, time_sha256=Path("/usr/bin/time"))
    meta = dict(rounds=rounds, cpus=sorted(os.sched_getaffinity(0)), processor=processor,
                kernel=platform.release(), python=platform.python_version(), instrumented=False,
                version=version(compiler, "--version"), time=version(tools["time_sha256"], "--version"),
                sources=sources(cases), cases={}, **{k: digest(p) for k, p in tools.items()})
    with TemporaryDirectory() as tmp, path.open("w", newline="") as f:
        work = Path(tmp)
        writer = csv.DictWriter(f, FIELDS, lineterminator="\n")
        writer.writeheader()
        for i, case in enumerate(cases):
            ref, want = reference(case, work)
            meta["cases"][case.name] = ref
            manifest = digest(work / "case.json")
            # Check the companion CLI outside all timings. A fallback would
            # change the completion record even if every sample matched.
            cmd = case.args(compiler) + ["--sim", "checked.jsonl", "--engine", "orc",
                                         "--batch-size", "256"]
            result = subprocess.run(cmd, cwd=work, check=True, capture_output=True, timeout=120)
            verify("rust", result.stdout, result.stderr, want, ref["samples"])
            nodes = None
            for r in range(rounds):
                first = ENGINES[(i+r) % 2]
                row = dict(case=case.name, round=r+1, vector_sha256=ref["vector_sha256"],
                           **trial(probe, work, first))
                validate(row, ref, first, meta.setdefault("llvm", row["llvm"]), nodes)
                nodes = row["nodes"]
                writer.writerow(row)
            if (digest(work / "checked.jsonl") != ref["vector_sha256"]
                    or digest(work / "case.json") != manifest):
                raise ValueError(f"{case.name}: inputs changed during replay")
            f.flush()
            print(case.name, rounds, "pairs matched", flush=True)
    if sources(cases) != meta["sources"] or any(digest(p) != meta[k] for k, p in tools.items()):
        raise ValueError("tools or sources changed during replay")
    meta["csv_sha256"] = digest(path)
    path.with_suffix(".json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")


def report(groups):
    table(["负载", "样本", "首次 解释器 / ORC ms", "配对变化",
           "换输入估算 解释器 / ORC ms", "配对变化", "复用已解码 / 已打包输入 ms", "配对变化"])
    for case, rows in groups.items():
        def pair(a, b):
            return f"{ms(rows, a):.3f} / {ms(rows, b):.3f}", f"{median(r[b]/r[a] for r in rows)-1:+.1%}"

        line(case, rows[0]["samples"], *pair("interpreter_total_ns", "orc_total_ns"),
             *pair("interpreter_replay_ns", "orc_replay_ns"),
             *pair("interpreter_decoded_ns", "orc_packed_ns"))
    print()
    table(["负载", "ORC 初始化 ms", "生成 IR ms", "解析 ms", "优化 ms", "编译 ms",
           "复用初始化 µs", "校验打包 ms", "解释器内核 ms", "原生首次 / 复用 ms",
           "合并进程 ms", "峰值 KiB"])
    for case, rows in groups.items():
        line(case, *(ms(rows, k) for k in ("orc_ns", *JIT)), ms(rows, "reuse_ns")*1000,
             ms(rows, "prepare_ns"), ms(rows, "interpreter_kernel_ns"),
             f"{ms(rows, 'first_ns'):.3f} / {ms(rows, 'repeat_ns'):.3f}",
             ms(rows, "elapsed_ns"), f"{median(r['peak_kib'] for r in rows):g}")


def summary(path, *, source=Path):
    meta = json.loads(path.with_suffix(".json").read_text(), object_pairs_hook=unique_fields)
    if not isinstance(meta, dict) or not isinstance(meta.get("cases"), dict):
        raise ValueError("missing ORC metadata or case inventory")
    cases = workloads() + workloads("extended")
    rounds = meta.get("rounds")
    cpus = meta.get("cpus")
    if (type(rounds) is not int or rounds < ROUNDS or rounds % 2
            or not isinstance(cpus, list) or not cpus or any(type(c) is not int or c < 0 for c in cpus)
            or sorted(set(cpus)) != cpus or meta.get("instrumented") is not False
            or any(not isinstance(meta.get(k), str) or not meta[k].strip()
                   for k in ("processor", "kernel", "python", "version", "time", "llvm"))
            or any(not isinstance(meta.get(k), str) or not re.fullmatch("[a-f0-9]{64}", meta[k])
                   for k in ("compiler", "probe", "time_sha256"))
            or meta.get("csv_sha256") != digest(path) or meta.get("sources") != sources(cases, source=source)
            or meta["cases"].keys() != CASES.keys()):
        raise ValueError("incomplete rounds, invalid tools, changed sources or CSV digest")
    groups = {case.name: [] for case in cases}
    with path.open() as f, TemporaryDirectory() as tmp:
        reader = csv.DictReader(f)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError("unexpected ORC measurement columns")
        for i, case in enumerate(cases):
            ref, _ = reference(case, Path(tmp))
            if ref != meta["cases"][case.name]:
                raise ValueError(f"{case.name}: changed replay reference")
            nodes = None
            for r in range(rounds):
                row = next(reader, None)
                if (not row or None in row or row["case"] != case.name or row["round"] != str(r+1)
                        or any(not re.fullmatch("[0-9]+", row[k] or "") for k in NUMERIC)):
                    raise ValueError(f"{case.name}: missing or invalid round {r+1}")
                for key in ("round", *NUMERIC):
                    row[key] = int(row[key])
                validate(row, ref, ENGINES[(i+r) % 2], meta["llvm"], nodes)
                nodes = row["nodes"]
                groups[case.name].append(row | totals(row))
        if next(reader, None) is not None:
            raise ValueError("unexpected extra ORC measurements")
    report(groups)
    return groups


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path)
    cli.add_argument("--probe", type=Path)
    cli.add_argument("--rounds", type=int, default=ROUNDS)
    out = cli.add_mutually_exclusive_group(required=True)
    out.add_argument("--csv", type=Path)
    out.add_argument("--summary", type=Path)
    args = cli.parse_args()
    if args.summary:
        return summary(args.summary)
    if (not args.compiler or not args.probe or args.rounds <= 0 or args.rounds % 2
            or args.csv.suffix != ".csv"):
        cli.error("compiler, ORC probe, positive even rounds and .csv output required")
    tools = [p.resolve(strict=True) for p in (args.compiler, args.probe)]
    for target in (args.csv, args.csv.with_suffix(".json")):
        if target.exists() and any(target.samefile(p) for p in tools):
            cli.error("output would overwrite a binary")
    measure(args.csv, *tools, args.rounds)
    if args.rounds >= ROUNDS:
        summary(args.csv)
    else:
        print(f"smoke only, formal report requires at least {ROUNDS} pairs per case")


if __name__ == "__main__":
    main()
