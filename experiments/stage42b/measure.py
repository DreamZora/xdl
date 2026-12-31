"""Verify project switches, then interleave cold and cached edits on a pinned CPU."""
import argparse
import csv
import json
import os
from pathlib import Path
import platform
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from xumi_tools.project import digest, encoded

from ..stage39b.shared import require
from ..stage39cost import ROUNDS
from . import EVIDENCE, config
from .__main__ import DEFAULTS
from .project import Catalog, select
from .switch import delivery, snapshot, switching


def schedule(choices, rounds):
    choices = sorted(choices, key=lambda choice: choice.name)
    for i in range(rounds):
        offset = i*7 % len(choices)
        order = choices[offset:] + choices[:offset]
        for index, choice in enumerate(order if i % 2 else reversed(order)):
            warm = (index + i//2) % 2 == 0
            yield i, choice, ("hot", "cold") if warm else ("cold", "hot")


def summarize(rows, choices, rounds):
    require([(r["round"], r["choice"], r["first"]) for r in rows]
            == [(i, c.name, order[0]) for i, c, order in schedule(choices, rounds)],
            "incorrect edit sequence")
    result = {}
    for choice in choices:
        subset = [row for row in rows if row["choice"] == choice.name]
        require(sum(row["first"] == "hot" for row in subset) == rounds//2,
                "unbalanced first positions")
        stats = {}
        for k in ("cold", "hot"):
            ns = sorted(row[k] for row in subset)
            require(ns[0] > 0 and all(type(x) is int for x in ns), "missing sample")
            stats[k] = dict(p50=median(ns), p95=ns[(95*rounds+99)//100-1])
        delta = [row["hot"] - row["cold"] for row in subset]
        stats.update(delta_p50=median(delta), faster=sum(x < 0 for x in delta))
        result[choice.name] = stats
    return result


def measure(catalog, programs, output, refs, cache):
    cpus = sorted(os.sched_getaffinity(0))
    require(len(cpus) == 1, "pin a single CPU with taskset")
    rows = []
    for i, choice, order in schedule(catalog.cases, ROUNDS):
        compiler = programs[config(choice.variant)[0]]
        sample = dict(round=i, choice=choice.name, first=order[0])
        for mode in order:
            with TemporaryDirectory(dir=output) as tmp:
                path = Path(tmp) / "project"
                start = perf_counter_ns()
                record, state = select(catalog, choice, compiler, path, cache if mode == "hot" else None)
                sample[mode] = perf_counter_ns() - start
                require(state == ("rebuilt" if mode == "cold" else "reused") and
                        snapshot(path, record) == refs[choice.name], f"incorrect edit {sample}")
        rows.append(sample)
    metrics = summarize(rows, catalog.cases, ROUNDS)
    csv_path = output / "samples.csv"
    with csv_path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=("round", "choice", "first", "cold", "hot"),
                                lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return dict(cpu=cpus, platform=platform.platform(), python=platform.python_version(),
                rounds=ROUNDS, samples_sha256=digest(csv_path), nanoseconds=metrics)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--evidence", type=Path, default=EVIDENCE)
    cli.add_argument("--verify-only", action="store_true")
    for name, path in DEFAULTS.items():
        cli.add_argument("--"+name, type=Path, default=path)
    args = cli.parse_args()
    programs = {name: getattr(args, name).resolve(strict=True) for name in DEFAULTS}
    catalog = Catalog(args.evidence)
    args.out.mkdir(parents=True, exist_ok=False)
    cache = args.out / "cache"
    checks = switching(catalog, programs, cache, args.out)
    checks["archive_sha256"] = catalog.sha256
    (args.out / "checks.json").write_bytes(encoded(checks))
    print(len(checks["cases"]), "choices", len(checks["steps"]), "cache requests",
          checks["errors"], flush=True)
    (args.out / "delivery.json").write_bytes(encoded(delivery(catalog, programs, args.out)))
    if not args.verify_only:
        result = measure(catalog, programs, args.out, checks["cases"], cache)
        result["checks_sha256"] = digest(args.out / "checks.json")
        (args.out / "report.json").write_bytes(encoded(result))
        print(len(result["nanoseconds"])*ROUNDS, "paired edits")


if __name__ == "__main__":
    main()
