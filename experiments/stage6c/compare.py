"""Pair the frozen 6a and 6b workloads across two compiler revisions."""
import argparse
import csv
from hashlib import sha256
from math import ceil
from pathlib import Path
from random import Random
from statistics import median
import subprocess

from ..orc.measure import measure as replay
from ..stage6a.measure import measure as edits

REPEATS = (1, 16, 256)


def paired(runs, count, keys):
    # Both historical generators use the same deterministic workload order.
    # Advancing each once preserves their original preparation and check costs.
    rng = Random(6)
    for _ in range(count):
        identity = None
        for position, revision in enumerate(rng.sample(list(runs), 2), 1):
            row = next(runs[revision], None)
            if row is None:
                raise ValueError(f"incomplete workload: {revision}")
            key = tuple(row[k] for k in keys)
            if identity is not None and identity != key:
                raise ValueError(f"unpaired workloads: {identity} vs {key}")
            identity = key
            yield dict(row, revision=revision, revision_position=position)
    if any(next(run, None) is not None for run in runs.values()):
        raise ValueError("unexpected extra workload")


def save(path, rows, keys, metrics, tail=False):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    groups = {}
    for row in rows:
        groups.setdefault(tuple(row[k] for k in keys), []).append(row)
    print(path.name, *keys, *(k + ("_P50/P95" if tail else "_P50") for k in metrics))
    for key, group in sorted(groups.items()):
        summary = []
        for metric in metrics:
            values = sorted(row[metric] for row in group)
            p95 = values[ceil(len(values) * 0.95) - 1]
            summary.append(f"{median(values):.3f}" + (f"/{p95:.3f}" if tail else ""))
        print(*key, *summary)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--baseline", type=Path, required=True)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--short-rounds", type=int, default=101)
    cli.add_argument("--long-rounds", type=int, default=7)
    args = cli.parse_args()
    if min(args.short_rounds, args.long_rounds) < 1:
        cli.error("use positive round counts")
    binaries = dict(baseline=args.baseline.resolve(strict=True),
                    candidate=args.compiler.resolve(strict=True))
    args.out.mkdir(parents=True, exist_ok=True)
    digests = {}
    for label, binary in binaries.items():
        for name in ("short.csv", "long.csv"):
            dest = args.out / name
            if dest.exists() and dest.samefile(binary):
                cli.error("output would overwrite compiler")
        digests[label] = sha256(binary.read_bytes()).hexdigest()
        version = subprocess.check_output([binary, "--version"], text=True, timeout=10).strip()
        print(label, binary, version, digests[label], flush=True)

    short = list(paired({k: edits(b, args.short_rounds) for k, b in binaries.items()},
                        4 * args.short_rounds, ("round", "scenario", "first", "samples")))
    long = list(paired({k: replay(b, args.long_rounds, REPEATS) for k, b in binaries.items()},
                       27 * args.long_rounds,
                       ("round", "top", "engine", "position", "repeats", "reuse_samples")))
    for label, binary in binaries.items():
        if sha256(binary.read_bytes()).hexdigest() != digests[label]:
            raise ValueError(f"{label} changed during measurement")
    save(args.out / "short.csv", short, ("scenario", "revision"), ("sim_ms", "rtl_ms"), tail=True)
    save(args.out / "long.csv", long, ("top", "engine", "repeats", "revision"),
         ("cold_ms", "reuse_ms", "total_ms", "edit_ms", "peak_kib", "edit_peak_kib"))


if __name__ == "__main__":
    main()
