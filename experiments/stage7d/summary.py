"""Validate the full 7d.1 inventory, then print the Markdown measurement tables."""

import argparse
from collections import defaultdict
import csv
import itertools
import json
from pathlib import Path
from statistics import median

from .cases import SUITES, workloads
from .measure import ENGINES


def read(path, fields, keys, rounds, frozen):
    data = defaultdict(list)
    with path.open() as f:
        for row in csv.DictReader(f):
            data[tuple(row[k] for k in fields)].append(row)
    if set(keys) != data.keys():
        raise ValueError(f"{path}: unexpected group inventory")
    for key, rows in data.items():
        if sorted(int(row["round"]) for row in rows) != list(range(1, rounds+1)):
            raise ValueError(f"{path}: incomplete or duplicate rounds for {key}")
        for row in rows:
            if "samples" in row and (int(row["samples"]), row["vector_sha256"]) != frozen[key[0]]:
                raise ValueError(f"{path}: changed reference for {key}")
    return data


def ms(rows, field):
    return median(int(row[field]) for row in rows) / 1e6


def spread(rows, field):
    v = sorted(int(row[field]) / 1e6 for row in rows)
    m = median(v)
    noise = 300 * median(abs(x - m) for x in v) / m
    return f"{m:.3f} ({v[0]:.3f}–{v[-1]:.3f})", noise


def table(header):
    print("| " + " | ".join(header) + " |")
    print("| --- |" + " ---: |" * (len(header) - 1))


def line(*values):
    print("| " + " | ".join(f"{v:.3f}" if isinstance(v, float) else str(v) for v in values) + " |")


def summarize(root, suite="base"):
    frozen = SUITES[suite]
    run = json.loads((root / "replay.json").read_text())
    profile = json.loads((root / "profile.json").read_text())
    if (run.get("suite", "base") != suite or profile.get("suite", "base") != suite
            or run["compiler"] != profile["compiler"] or run["rounds"] != 7):
        raise ValueError("inconsistent suite, candidate or incomplete baseline")
    replay = read(root / "replay.csv", ("case", "engine"),
                  itertools.product(frozen, ENGINES), 7, frozen)
    profiles = read(root / "profile.csv", ("case",), [(c,) for c in frozen], 7, frozen)
    if suite == "base":
        uart = json.loads((root / "uart-check.json").read_text())
        if uart["sha256"] != run["compiler"] or uart["status"] != "ok":
            raise ValueError("inconsistent UART baseline")
        sequence = ("unchanged", "comment", "body", "error", "repair")
        edits = read(root / "edits.csv", ("case", "edit"),
                     itertools.product(frozen, sequence), 101, frozen)
        for (name, change), rows in edits.items():
            if any(r["outcome"] != ("E_NAME" if change == "error" else "sv") for r in rows):
                raise ValueError(f"{name}: bad outcome for {change}")
    clocked = {case.name for case in workloads(suite) if "rst" in case.inputs}
    for name, (n, _) in frozen.items():
        for r in profiles[name,]:
            if int(r["settles"]) != (2*n-1 if name in clocked else n):
                raise ValueError(f"{name}: wrong number of evaluations")
        for engine in ENGINES:
            for r in replay[name, engine]:
                total = sum(int(r[k + "_ns"]) for k in ("export", "lint", "compile", "run", "verify"))
                if (int(r["total_ns"]) != total or int(r["peak_kib"]) < int(r["run_kib"])
                        or (engine != "rust" and int(r["kernel_ns"]) <= 0)):
                    raise ValueError(f"{name}: incomplete measurements for {engine}")
    print("### 从源码到完整结果\n")
    table(["负载与路径", "前两项 ms", "全程 ms（最小–最大）", "波动带", "运行 ms", "峰值 KiB"])
    for name, engine in itertools.product(frozen, ENGINES):
        rows = replay[name, engine]
        total, noise = spread(rows, "total_ns")
        line(f"{name} / {engine}", ms(rows, "first_two_ns"), total, f"{noise:.1f}%",
             ms(rows, "run_ns"), median(int(r["peak_kib"]) for r in rows))
    print("\n### 预解码内核和 Rust 的提速目标\n")
    table(["负载", "样本", "Rust ms（最小–最大）", "波动带", "Icarus ms", "Verilator ms",
           "Rust 目标 ms"])
    for name, (n, _) in frozen.items():
        raw = profiles[name,]
        duration, noise = spread(raw, "kernel_ns")
        line(name, n, duration, f"{noise:.1f}%", ms(replay[name, "icarus"], "kernel_ns"),
             ms(replay[name, "verilator"], "kernel_ns"), ms(raw, "kernel_ns") * 0.8)
    print("\n### Rust 插桩、编解码和输出方式\n")
    table(["负载", "图节点", "求值", "采样", "提交", "余项", "分配次数/样本", "解码 ms",
           "编码 ms", "管道 ms", "文件 ms"])
    for name, (n, _) in frozen.items():
        rows = profiles[name,]
        parts = [f"{median(int(r[key+'_ns']) / int(r['instrumented_ns']) for r in rows):.1%}"
                 for key in ("settle", "observe", "commit", "dispatch")]
        line(name, rows[0]["nodes"], *parts, median(int(r["allocations"]) for r in rows) / n,
             *(ms(rows, k+"_ns") for k in ("decode", "encode", "pipe", "file")))
    if suite != "base":
        return
    print("\n### 编辑与首条诊断\n")
    table(["负载", "冷改逻辑", "热改逻辑", "热移注释", "冷诊断", "热诊断", "热修复"])
    for name in frozen:
        def percentiles(edit, field="warm_ns"):
            v = sorted(int(r[field]) / 1e6 for r in edits[name, edit])
            return f"{v[50]:.3f} / {v[95]:.3f}"
        line(name, percentiles("body", "cold_ns"), percentiles("body"), percentiles("comment"),
             percentiles("error", "cold_ns"), percentiles("error"), percentiles("repair"))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path)
    cli.add_argument("--suite", choices=SUITES, default="base")
    args = cli.parse_args()
    summarize(args.directory, args.suite)
