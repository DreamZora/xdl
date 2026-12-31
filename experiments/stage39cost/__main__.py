"""Run with three independent release directories containing xumi and examples/forward_cost."""
import argparse
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import subprocess
from time import perf_counter_ns

from ..stage39b.shared import DEPTHS, VARIANTS, prepare, require
from . import FEATURES, FIELDS, HERE, ROUNDS, config, digest, schedule, summarize


def command(work, *argv):
    start = perf_counter_ns()
    result = subprocess.run(argv, cwd=work, capture_output=True, timeout=60, check=True)
    elapsed = perf_counter_ns()-start
    require(not result.stderr, result.stderr[:400])
    return result.stdout, elapsed


def sample(work, directory, fmt, expected):
    program = directory/"xumi"
    opts = (program, "Ram.xum", "--image", "DATA=data.hex")
    simulation = (*opts, "--sim", "checks.jsonl", "--batch-size", "256")
    probe = json.loads(command(work, directory/"examples/forward_cost", fmt)[0])
    ns = probe.pop("ns")
    output, ns["cli_emit"] = command(work, *opts, "--emit", fmt)
    require(sha256(output).hexdigest() == probe["sha256"], "different CLI output")
    replay, ns["cli_sim"] = command(work, *simulation)
    require(replay == expected, "unexpected CLI trace")
    resident = command(work, "/usr/bin/time", "-o", "peak", "-f", "%M", *simulation)[0]
    require(resident == expected, "RSS run skipped checks")
    require(set(ns) == set(FIELDS), "missing timing")
    return probe, ns | dict(rss_kib=int((work/"peak").read_text()))


def expected_output(work):
    lines = []
    for i, line in enumerate((work/"checks.jsonl").read_text().splitlines(), 1):
        row = json.loads(line)
        lines.append(dict(before=row.get("before"), after=row["expect"], sample=i))
    lines.append(dict(status="ok", engine="interpreter", samples=len(lines), checked=len(lines)))
    return b"".join((json.dumps(row, separators=(",", ":"), sort_keys=True)+"\n").encode() for row in lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for mode in FEATURES:
        parser.add_argument("--"+mode, type=Path, required=True, metavar="RELEASE")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    roots = {mode: getattr(args, mode).resolve(strict=True) for mode in FEATURES}
    programs = {f"{k}/{name}": p/name for k, p in roots.items() for name in ("xumi", "examples/forward_cost")}
    hashes = {k: digest(p) for k, p in programs.items()}
    require(len(set(hashes.values())) == len(programs), "reused executable")
    cpu = sorted(os.sched_getaffinity(0))
    if not args.smoke:
        require(len(cpu) == 1, "choose a single logical CPU with taskset")
    cases, expected, rows = {}, {}, []
    for depth in DEPTHS:
        for label in VARIANTS:
            work = out/str(depth)/label
            work.mkdir(parents=True)
            prepare(work, depth, manual=label == "manual_sv")
            key = f"{depth}/{label}"
            expected[key] = expected_output(work)
            build, fmt = config(label)
            warm, _ = sample(work, roots[build], fmt, expected[key])
            cases[key] = warm | dict(trace=digest(work/"checks.jsonl"), source=digest(work/"Ram.xum"),
                                     image=digest(work/"data.hex"),
                                     cli_output=sha256(expected[key]).hexdigest())
    rounds = 1 if args.smoke else ROUNDS
    for index, depth, label in schedule(rounds):
        key = f"{depth}/{label}"
        build, fmt = config(label)
        meta, values = sample(out/key, roots[build], fmt, expected[key])
        require(all(cases[key][k] == v for k, v in meta.items()), f"changed {key}")
        rows.append(dict(round=index, depth=depth, variant=label, **values))
    require(hashes == {k: digest(p) for k, p in programs.items()}, "changed executable")
    summary = summarize(rows, cases, rounds)
    with (out/"samples.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    result = dict(rounds=rounds, hashes=hashes, cases=cases, cpu=cpu, platform=platform.platform(),
                  model=next(line.split(": ")[1] for line in Path("/proc/cpuinfo").read_text().splitlines()
                             if line.startswith("model name")), samples=digest(out/"samples.csv"),
                  summary=summary, probe=digest(HERE.parents[1]/"examples/forward_cost.rs"))
    (out/"report.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
    for key, row in summary.items():
        print(key, round(row["build"]["p50"]/1000, 2), round(row["emit"]["p50"]/1000, 2),
              round(cases[key]["samples"]*1000/row["replay"]["p50"], 3))


if __name__ == "__main__":
    main()
