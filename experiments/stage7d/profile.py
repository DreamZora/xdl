"""Time a predecoded interpreter separately from diagnostic and transport probes."""

import argparse
import csv
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from .cases import SUITES, prepare, workloads
from .measure import compare, digest

DISPATCH_PARTS = ("validate_ns", "drive_ns")


def transfer(cmd, work, expected, pipe):
    # Measure to child exit. Reading the completed file and all comparisons are outside.
    with (work / "response").open("w+b") as sink:
        start = perf_counter_ns()
        p = subprocess.run(cmd, cwd=work, check=True, timeout=30,
                           stdout=subprocess.PIPE if pipe else sink, stderr=subprocess.PIPE)
        elapsed = perf_counter_ns() - start
        if p.stderr:
            raise ValueError(p.stderr)
        sink.seek(0)
        compare(p.stdout if pipe else sink.read(), expected)
    return elapsed


def probe(path, work, n, expected, instrumented):
    p = subprocess.run([path, "case.json", "checked.jsonl"], cwd=work, capture_output=True,
                       check=True, timeout=60)
    row = json.loads(p.stdout)
    if (p.stderr or row["instrumented"] is not instrumented or row["samples"] != n
            or row["encoded_bytes"] != len(expected) + len(str(n)) - 1):
        raise ValueError(f"invalid profile: {row} {p.stderr!r}")
    if instrumented:
        if sum(row[k + "_ns"] for k in ("settle", "observe", "commit", "dispatch")) != row["kernel_ns"]:
            raise ValueError("inconsistent profile breakdown")
        # Probes before 7d.2d reported dispatch as a single residual.
        if any(key in row for key in DISPATCH_PARTS):
            parts = [row.get(key) for key in DISPATCH_PARTS]
            if (any(type(t) is not int or t < 0 for t in parts)
                    or sum(parts) > row["dispatch_ns"]):
                raise ValueError("inconsistent dispatch breakdown")
    return row


def capture_mode(ordinary, instrumented):
    # Probes from 7d.1 through 7d.2a produced owned maps with no marker.
    mode = ordinary.get("capture", "maps")
    if mode not in ("maps", "slots") or instrumented.get("capture", "maps") != mode:
        raise ValueError("inconsistent output capture modes")
    return mode


def arithmetic_mode(ordinary, instrumented):
    # Up to 7d.2b both probes always used BigUint and omitted this field.
    if "arithmetic" not in ordinary and "arithmetic" not in instrumented:
        return "biguint"
    mode = ordinary.get("arithmetic")
    if mode != instrumented.get("arithmetic") or mode not in ("u64", "u128", "biguint"):
        raise ValueError("inconsistent arithmetic in plain and instrumented builds")
    return mode


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ("compiler", "ordinary", "instrumented", "csv"):
        cli.add_argument("--" + arg, type=Path, required=True)
    cli.add_argument("--suite", choices=SUITES, default="base")
    cli.add_argument("--rounds", type=int, default=7)
    args = cli.parse_args()
    if args.rounds < 1:
        cli.error("rounds must be positive")
    binaries = [p.resolve(strict=True) for p in (args.compiler, args.ordinary, args.instrumented)]
    compiler, ordinary, instrumented = binaries
    signatures = list(map(digest, binaries))
    capture = None
    arithmetic = {}
    fields = ("case round first samples vector_sha256 nodes build_ns model_ns decode_ns "
              "kernel_ns check_ns encode_ns encoded_bytes instrumented_ns settles settle_ns "
              "observe_ns commit_ns dispatch_ns allocations allocated_bytes pipe_ns file_ns").split()
    with args.csv.open("w", newline="") as f, TemporaryDirectory() as tmp:
        writer = csv.DictWriter(f, [*fields, *DISPATCH_PARTS], lineterminator="\n")
        writer.writeheader()
        work = Path(tmp)
        for i, case in enumerate(workloads(args.suite)):
            n, expected, _, fingerprint = prepare(case, work)
            cmd = case.args(compiler) + ["--sim", "inputs.jsonl"]
            for r in range(args.rounds):
                order = [bool((i+r) % 2), not (i+r) % 2]
                times = {"pipe_ns" if pipe else "file_ns": transfer(cmd, work, expected, pipe)
                         for pipe in order}
                raw = probe(ordinary, work, n, expected, False)
                debug = probe(instrumented, work, n, expected, True)
                engine = arithmetic_mode(raw, debug)
                if arithmetic.setdefault(case.name, engine) != engine:
                    raise ValueError(f"{case.name}: arithmetic changed during replay")
                mode = capture_mode(raw, debug)
                if capture is not None and capture != mode:
                    raise ValueError("output capture changed during replay")
                capture = mode
                if debug["nodes"] != raw["nodes"] or debug["settles"] != (
                        2*n-1 if "rst" in case.inputs else n):
                    raise ValueError(f"{case.name}: mismatched builds or settle count")
                row = dict(case=case.name, round=r+1, first="pipe" if order[0] else "file",
                           vector_sha256=fingerprint, instrumented_ns=debug["kernel_ns"], **times)
                for key in fields:
                    if key not in row:
                        row[key] = raw[key] if key in raw else debug[key]
                row.update((key, debug.get(key)) for key in DISPATCH_PARTS)
                writer.writerow(row)
            print(case.name, args.rounds, "matched", flush=True)
    if signatures != list(map(digest, binaries)):
        raise ValueError("binary changed during replay")
    meta = dict(zip(("compiler", "ordinary", "instrumented"), signatures))
    meta["capture"] = capture
    meta["arithmetic"] = arithmetic
    if args.suite != "base":
        meta["suite"] = args.suite
    args.csv.with_suffix(".json").write_text(json.dumps(meta, indent=2) + "\n")


if __name__ == "__main__":
    main()
