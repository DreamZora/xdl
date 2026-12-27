"""Rebuild each isolated F15 arm, compare hardware, optionally verify the archive."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import mkdtemp

from ..stage11.flow import MANIFEST, resolve, tools
from ..stage33b.__main__ import digest
from . import HERE, HOLDS, FORMATS, design, require
from .hardware import evaluate, SEEDS
from .oracle import trace
from .project import project

BUILDS = ("plain", "experimental-local-types", "experimental-local-types,llvm-orc")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=Path("target/p45a"))
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    builds = [(args.base/name).resolve(strict=True) for name in BUILDS]
    directory = Path(mkdtemp(dir=args.base, prefix="run-")).resolve()
    print(directory, flush=True)
    base, model, versions = tools(directory, resolve(MANIFEST))
    report = dict(tools=versions, builds={path.name: digest(path) for path in builds},
                  seeds=list(SEEDS), top=digest(HERE/"DualFilter.xdl"), cases={})
    jobs = {}
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for hold in HOLDS:
            d, key = design(hold), str(hold)
            rows, counts = trace(hold)
            case, snapshots = project(directory/key, builds, hold, rows)
            case["coverage"] = counts
            report["cases"][key] = case
            for arm, snapshot in snapshots.items():
                case[arm]["hardware"] = {}
                for fmt in FORMATS:
                    work = directory/key/(arm+"-"+fmt)
                    jobs[key, arm, fmt] = pool.submit(evaluate, work, d, fmt, snapshot[fmt],
                                                      rows, base, model)
        for (key, arm, fmt), job in jobs.items():
            row = job.result()
            report["cases"][key][arm]["hardware"][fmt] = row
            print(key, arm, fmt, row["cells"], flush=True)
    require(report["builds"] == {path.name: digest(path) for path in builds}, "compiler changed")
    (directory/"results.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    if args.compare:
        archive = json.loads((HERE/"results.json").read_text())
        if archive["builds"] != report["builds"]:
            print("compiler hashes differ, comparing outputs and tools")
            archive["builds"] = report["builds"]
        require(archive == report, "different input, outputs, mapping, or tools")


if __name__ == "__main__":
    main()
