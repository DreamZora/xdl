"""Recheck one suite of kernels on two ordinary builds, alternating order."""

import argparse
import csv
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from .cases import SUITES, prepare, workloads
from .measure import digest
from .profile import probe
from .sampling import BUILDS
from .summary import line, ms, read, spread, table


def summary(path, probes, suite="base", rounds=10):
    if rounds < 10 or rounds % 2:
        raise ValueError("require at least ten balanced pairs")
    cases = SUITES[suite]
    pairs = read(path, ("case",), [(c,) for c in cases], rounds, cases)
    table(["负载", "旧内核 ms / 波动带", "新内核 ms / 波动带", "配对变化", "新版更快的对数"])
    for i, case in enumerate(cases):
        rows = pairs[case,]
        ratios = []
        for row in rows:
            a, b = int(row["baseline_ns"]), int(row["candidate_ns"])
            if (min(a, b) <= 0 or row["first"] != BUILDS[(i+int(row["round"])-1) % 2]
                    or any(row[k+"_sha256"] != probes[k] for k in BUILDS)):
                raise ValueError(f"{case}: inconsistent ordinary probes or order")
            ratios.append(b/a)
        times = [f"{ms(rows, k):.3f} / {spread(rows, k)[1]:.1f}%"
                 for k in ("baseline_ns", "candidate_ns")]
        line(case, *times, f"{median(ratios)-1:+.1%}", f"{sum(r < 1 for r in ratios)}/{rounds}")

    return pairs


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ("baseline", "candidate", "csv"):
        cli.add_argument("--" + arg, type=Path, required=True)
    cli.add_argument("--suite", choices=SUITES, default="base")
    cli.add_argument("--rounds", type=int, default=10)
    args = cli.parse_args()
    if args.rounds < 2 or args.rounds % 2 or args.csv.suffix != ".csv":
        cli.error("require an even number of pairs and a CSV file")
    paths = [p.resolve(strict=True) for p in (args.baseline, args.candidate)]
    if args.csv.exists() and any(args.csv.samefile(p) for p in paths):
        cli.error("output would overwrite a probe")
    hashes = list(map(digest, paths))
    with args.csv.open("w", newline="") as f, TemporaryDirectory() as tmp:
        work = Path(tmp)
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["case", "round", "first", "samples", "vector_sha256",
                         "baseline_sha256", "candidate_sha256", "baseline_ns", "candidate_ns"])
        for i, case in enumerate(workloads(args.suite)):
            n, expected, _, fingerprint = prepare(case, work)
            ratios = []
            for r in range(args.rounds):
                first = (i + r) % 2
                times = [0, 0]
                for j in (first, 1 - first):
                    result = probe(paths[j], work, n, expected, False)
                    times[j] = result["kernel_ns"]
                    if times[j] <= 0:
                        raise ValueError(f"{case.name}: incomplete kernel time")
                writer.writerow([case.name, r+1, ("baseline", "candidate")[first], n,
                                 fingerprint, *hashes, *times])
                ratios.append(times[1] / times[0])
            print(case.name, f"median paired change {median(ratios) - 1:+.1%}", flush=True)
    if hashes != list(map(digest, paths)):
        raise ValueError("build changed during measurement")


if __name__ == "__main__":
    main()
