"""Rebuild both RTLIL forms and compare three mapping profiles for Probe."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from itertools import product
from pathlib import Path
import shutil
from tempfile import mkdtemp

from xumi_tools.project import digest, encoded
from xumi_tools.timing import LIBRARIES, require
from ..stage30c import FORMATS
from ..stage30c.measure import load
from ..stage35a import PROFILES
from ..stage35b import HERE as STAGE35B
from . import WIDTH, RADIX, HERE
from .measure import measure
from .loads import collect
from .paths import MODES, SLOW, compare

BASE = STAGE35B/"report.json"


def decide(rows):
    scores = {}
    for profile in PROFILES:
        group = [r for r in rows if r["profile"] == profile]
        require(sorted(r["fmt"] for r in group) == sorted(FORMATS), "E_CASE", profile)
        views = [r["views"][corner] for r in group for corner in LIBRARIES]
        if any(v[m]["violations"] for v in views for m in MODES):
            continue
        worst = min(Decimal(v["max"]["slack_ns"]) for v in views)
        area = max(Decimal(r["mapped"]["area"]) for r in group)
        scores[profile] = (-worst, area)
    return min(scores, key=scores.get) if scores else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--liberty", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    parent = Path("target/stage40a")
    parent.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(prefix="run-", dir=parent)).resolve()
    print(root, flush=True)
    reference = load(BASE)
    refs = {r["fmt"]: r for r in reference["rows"] if r["width"] == WIDTH and r["radix"] == RADIX}
    compiler = args.compiler.resolve(strict=True)
    tools = {name: digest(compiler if name == "xumi" else Path(shutil.which(name))) for name in reference["tools"]}
    models = {}
    for corner, expected in LIBRARIES.items():
        file = args.liberty/f"sg13g2_stdcell_{corner}.lib"
        require(digest(file) == expected, "E_LIBRARY", file)
        models[corner] = file.read_bytes()

    def worker(case):
        fmt, profile = case
        work = root/f"{fmt}-{profile}"
        row = measure(work, compiler, models, refs[fmt], profile)
        (work/"row.json").write_bytes(encoded(row))
        print(work.name, row["mapped"]["area"], [v["max"]["slack_ns"] for v in row["views"].values()],
              flush=True)
        return case, row

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        rows = dict(pool.map(worker, product(FORMATS, PROFILES)))
    require(digest(compiler) == tools["xumi"], "E_DRIFT", "compiler changed during run")
    changes = {f"{fmt}-{profile}": compare(root, rows[fmt, "base"], row)
               for (fmt, profile), row in rows.items() if profile != "base"}
    report = dict(baseline=digest(BASE), tools=tools, libraries=LIBRARIES, rows=list(rows.values()),
                  paths=changes, selected=decide(rows.values()),
                  loads=collect(root, rows, changes, models[SLOW]))
    (root/"report.json").write_bytes(encoded(report))
    if args.compare:
        archive = load(HERE/"report.json")
        print("different tool builds:", [k for k in tools if tools[k] != archive["tools"][k]])
        require(dict(report, tools=archive["tools"]) == archive, "E_DRIFT", root)
    print("selected:", report["selected"])


if __name__ == "__main__":
    main()
