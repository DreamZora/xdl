"""Measure the public RAM workloads on the uninstrumented engine_reuse probe."""
import argparse
import json
import os
from pathlib import Path
import subprocess
from statistics import median
from tempfile import TemporaryDirectory

from ..stage72 import require
from . import CASES, ENGINES, prepare, request
from .measure import COUNT, fixtures, schedule


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("probe", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    probe = args.probe.resolve(strict=True)
    cpus = os.sched_getaffinity(0)
    require(len(cpus) == 1, "pin to one logical CPU")
    data = {"cpu": next(iter(cpus)), "windows": []}
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        prepare(root)
        cases = {case: fixtures(root, case) for case in CASES}
        for case in CASES:
            req = request(case, "orc", case + ".jsonl")
            spec = dict(sources=[req["top"]], params={}, images=req["images"])
            (root / case).write_text(json.dumps(spec))
        for window in range(2):
            results = []
            for index, case, engine, _ in schedule(["probe"], window):
                run = subprocess.run([probe, case, case + ".jsonl", engine, "2"], cwd=root,
                                     check=True, capture_output=True, timeout=60)
                report = json.loads(run.stderr)
                require(report["engine"] == engine and report["samples"] == COUNT
                        and not report["instrumented"] and report["repeats"] == 2
                        and [r["reused"] for r in report["runs"]] == [False, True], report)
                require(run.stdout == cases[case][engine, "cli"][1] * 2, (index, engine, case))
                results.append(dict(case=case, round=index, **report))
            data["windows"].append(results)
            for case in CASES:
                for engine in ENGINES:
                    rows = [r for r in results if r["case"] == case and r["engine"] == engine]
                    runs = [r["runs"] for r in rows]
                    print(window + 1, case, engine, "median µs",
                          "pack", round(median(r["prepare_ns"] for r in rows) / 1000, 1))
                    for phase in range(2):
                        print(phase, {k: round(median(r[phase][k] for r in runs) / 1000, 1)
                                      for k in runs[0][phase] if k.endswith("_ns")})
    with args.out.open("x") as stream:
        json.dump(data, stream, separators=(",", ":"))
        stream.write("\n")


if __name__ == "__main__":
    main()
