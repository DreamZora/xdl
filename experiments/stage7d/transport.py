"""Compare complete CLI traces over a pipe and a file, rotating modes in each round."""

import argparse
import csv
from itertools import permutations, product
import json
import os
from pathlib import Path
import platform
from statistics import median
from tempfile import TemporaryDirectory

from .cases import EXTENDED, FROZEN, prepare, workloads
from .measure import digest, run, verify, version
from .profile import transfer
from .summary import line, read, spread, table


CASES = FROZEN | EXTENDED
MODES = ("baseline", "default", "batch")
ORDERS = list(permutations(MODES))
FIELDS = "case round position mode first samples vector_sha256 trace_bytes pipe_ns file_ns".split()


def schedule(index, r):
    # Six successive rounds cover all orders. Each mode alternates its first sink.
    for mode in ORDERS[(index + r) % len(ORDERS)]:
        yield mode, (index + r + MODES.index(mode)) % 2 == 0


def commands(case, baseline, candidate, batch_size):
    inputs = ["--sim", "inputs.jsonl"]
    return {"baseline": case.args(baseline) + inputs,
            "default": case.args(candidate) + inputs,
            "batch": case.args(candidate) + inputs + ["--batch-size", str(batch_size)]}


def measure(args):
    old, new = (p.resolve(strict=True) for p in (args.baseline, args.candidate))
    cases = [c for c in workloads() + workloads("extended") if c.name in args.cases]
    sources = {str(p.relative_to(Path.cwd())): digest(p) for c in cases for p in c.sources}
    processor = next(s.split(":")[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
                     if s.startswith("model name"))
    meta = dict(baseline=digest(old), candidate=digest(new), rounds=args.rounds,
                versions=[version(p, "--version") for p in (old, new)], batch_size=args.batch_size,
                sources=sources, inputs={}, peak_kib={}, cpus=sorted(os.sched_getaffinity(0)),
                processor=processor, kernel=platform.release(), python=platform.python_version())
    with args.csv.open("w", newline="") as f, TemporaryDirectory() as tmp:
        writer = csv.DictWriter(f, FIELDS, lineterminator="\n")
        writer.writeheader()
        work = Path(tmp)
        for index, case in enumerate(cases):
            n, expected, _, fingerprint = prepare(case, work)
            meta["inputs"][case.name] = digest(work / "inputs.jsonl")
            cmds = commands(case, old, new, args.batch_size)
            for r in range(args.rounds):
                for pos, (mode, first_pipe) in enumerate(schedule(index, r), 1):
                    times = {"pipe_ns" if pipe else "file_ns":
                             transfer(cmds[mode], work, expected, pipe)
                             for pipe in (first_pipe, not first_pipe)}
                    writer.writerow(dict(case=case.name, round=r+1, position=pos, mode=mode,
                                         first="pipe" if first_pipe else "file", samples=n,
                                         vector_sha256=fingerprint, trace_bytes=len(expected), **times))
                f.flush()
            # GNU time runs separately, with the same pipe trace and byte check.
            peaks = meta["peak_kib"][case.name] = {}
            for mode, cmd in cmds.items():
                out, err, _, peaks[mode] = run(cmd, work)
                verify("rust", out, err, expected, n)
            if digest(work / "inputs.jsonl") != meta["inputs"][case.name]:
                raise ValueError("input changed during measurement")
            print(case.name, args.rounds, "matched", flush=True)
    if (digest(old) != meta["baseline"] or digest(new) != meta["candidate"]
            or any(digest(Path(p)) != h for p, h in sources.items())):
        raise ValueError("compiler or sources changed during measurement")
    meta["csv_sha256"] = digest(args.csv)
    args.csv.with_suffix(".json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")


def summary(path):
    meta = json.loads(path.with_suffix(".json").read_text())
    if (meta["rounds"] < 7 or meta["batch_size"] < 1 or set(meta["inputs"]) != CASES.keys()
            or meta["csv_sha256"] != digest(path)):
        raise ValueError("incomplete or mismatched transport measurement")
    rows = read(path, ("case", "mode"), product(CASES, MODES), meta["rounds"], CASES)
    for index, case in enumerate(CASES):
        sizes = set()
        for mode in MODES:
            group = rows[case, mode]
            group.sort(key=lambda row: int(row["round"]))
            for r, row in enumerate(group):
                pos = int(row["position"])
                sizes.add(int(row["trace_bytes"]))
                if (not 1 <= pos <= len(MODES) or row["first"] not in ("pipe", "file")
                        or list(schedule(index, r))[pos-1] != (mode, row["first"] == "pipe")
                        or int(row["pipe_ns"]) <= 0 or int(row["file_ns"]) <= 0
                        or meta["peak_kib"][case][mode] <= 0):
                    raise ValueError(f"{case}: inconsistent schedule or invalid measurements")
        if len(sizes) != 1 or sizes.pop() <= 0:
            raise ValueError(f"{case}: inconsistent trace size")
    for sink, title in (("pipe_ns", "管道"), ("file_ns", "文件")):
        table([title, "旧版 ms / 波动带", "新版 ms / 波动带",
               f"批量 {meta['batch_size']} ms / 波动带", "新版对旧版", "批量对新版"])
        for case in CASES:
            groups = [rows[case, mode] for mode in MODES]
            times = [[int(r[sink]) for r in group] for group in groups]
            medians = [f"{median(t)/1e6:.3f} / {spread(g, sink)[1]:.1f}%"
                       for t, g in zip(times, groups)]
            changes = [median(y/x for x, y in zip(a, b)) - 1 for a, b in zip(times, times[1:])]
            line(case, *medians, *(f"{d:+.1%}" for d in changes))
        print()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--baseline", type=Path)
    cli.add_argument("--candidate", type=Path)
    cli.add_argument("--cases", choices=CASES, nargs="+", default=list(CASES))
    cli.add_argument("--rounds", type=int, default=7)
    cli.add_argument("--batch-size", type=int, default=256)
    action = cli.add_mutually_exclusive_group(required=True)
    action.add_argument("--csv", type=Path)
    action.add_argument("--summary", type=Path)
    args = cli.parse_args()
    if args.summary:
        summary(args.summary)
        return
    if not args.baseline or not args.candidate or args.csv.suffix != ".csv":
        cli.error("--baseline, --candidate and a .csv output are required")
    if min(args.rounds, args.batch_size) < 1 or len(set(args.cases)) != len(args.cases):
        cli.error("positive rounds and batch size, distinct cases required")
    measure(args)


if __name__ == "__main__":
    main()
