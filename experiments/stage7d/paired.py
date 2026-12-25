"""Recheck the original six kernels on two ordinary builds, alternating order."""

import argparse
import csv
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from .cases import prepare, workloads
from .measure import digest
from .profile import probe


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ("baseline", "candidate", "csv"):
        cli.add_argument("--" + arg, type=Path, required=True)
    args = cli.parse_args()
    paths = [p.resolve(strict=True) for p in (args.baseline, args.candidate)]
    hashes = list(map(digest, paths))
    with args.csv.open("w", newline="") as f, TemporaryDirectory() as tmp:
        work = Path(tmp)
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["case", "round", "first", "samples", "vector_sha256",
                         "baseline_sha256", "candidate_sha256", "baseline_ns", "candidate_ns"])
        for i, case in enumerate(workloads()):
            n, expected, _, fingerprint = prepare(case, work)
            ratios = []
            for r in range(10):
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
