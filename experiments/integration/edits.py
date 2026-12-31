"""Reuse the full edit protocol for the same pair of builds as the system and replay tests."""
import argparse
import gzip
import json
import os
from pathlib import Path

from xumi_tools.coverage import require
from ..stage74 import digest, encoded
from ..stage86edits import RC2
from ..stage86first.report import decision
from ..stage86reuse import CPUS, EDITS
from ..stage86reuse.measure import measure_programs
from ..stage86reuse.report import summarize_programs
from ..stage88release.build import binary
from . import HERE, RECEIPT
from .build import COMMIT, FINAL, PRODUCTION, identity


def review(windows, *, production=False):
    info = json.loads((FINAL if production else RECEIPT).read_bytes())
    require(info["programs"]["A"] == RC2 and info["commit"] == (PRODUCTION if production else COMMIT),
            "wrong revisions")
    results = summarize_programs(windows, info, info["programs"]["B"])
    status = decision(results)
    summary = []
    for win in results["windows"]:
        for name, case in win["systems"].items():
            steps = case["steps"]
            pct = [100 * (1 - steps[k]["wall"]["ratio"]) for k in EDITS]
            summary.append(dict(cpu=win["host"]["cpu"], system=name, min_pct=min(pct), max_pct=max(pct),
                                tail=case["tail"], gains=case["gains"], peak=case["peak"]))
    return dict(**status, edits=summary)


def collect(root, *, production=False):
    info = identity(root, production=production)
    a, b = (binary(root, k) for k in "AB")
    programs = dict(A=a, R=a, B=b)
    ids = dict(A=RC2, R=RC2, B=info["programs"]["B"])

    def check():
        require(identity(root, production=production) == info and {k: digest(v) for k, v in programs.items()} == ids,
                "changed program or source")

    require(0 <= os.getloadavg()[0] < 12, "high starting load")
    return [measure_programs(programs, ids, info, cpu, check) for cpu in CPUS]


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--work", type=Path)
    cli.add_argument("--out", type=Path)
    cli.add_argument("--production", action="store_true")
    args = cli.parse_args()
    path = HERE / ("production-edits.json.gz" if args.production else "edits.json.gz")
    if args.work and args.out:
        path = args.out
        rows = collect(args.work.resolve(), production=args.production)
        with path.open("xb") as dest:
            dest.write(gzip.compress(encoded(rows), mtime=0))
    elif args.work or args.out:
        cli.error("supply both --work and --out")
    print(json.dumps(review(json.loads(gzip.decompress(path.read_bytes())), production=args.production), indent=2))
