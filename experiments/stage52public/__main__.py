"""Evaluate 52d public applications and P1 library swaps on released or trial compilers."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from shutil import which

from ..rtl_map.audit import require
from ..stage7d.measure import digest
from . import HERE
from .runner import execute, invalid, matrix


def compare(result, prior):
    print("different builds", result["programs"] != prior["programs"])
    require({**result, "programs": prior["programs"]} == prior, "changed replay")


def recorded(legacy=False, first=False):
    prior = json.loads((HERE/("legacy.json" if legacy else "results.json")).read_bytes())
    if not legacy and not first:
        delta = json.loads((HERE/"frozen.json").read_bytes())
        prior["programs"] = delta["programs"]
        prior["rejected"].update(delta["rejected"])
    return prior


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--compiler", type=Path, required=True)
    p.add_argument("--orc", type=Path, required=True)
    p.add_argument("--legacy", action="store_true", help="only ordinary Xumi")
    p.add_argument("--first", action="store_true", help="compare diagnostics with the original trial")
    p.add_argument("--quick", action="store_true", help="omit hardware checks")
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--compare", action="store_true")
    p.add_argument("--json", type=Path)
    args = p.parse_args()
    exe, jit = args.compiler.resolve(strict=True), args.orc.resolve(strict=True)
    programs = dict(compiler=digest(exe), orc=digest(jit))
    rows = {}
    tools = {} if args.quick else {name: digest(Path(which(name))) for name in ("yosys", "iverilog", "vvp")}
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        jobs = {key: pool.submit(execute, exe, jit, args.quick, *entry)
                for key, entry in matrix(args.legacy)}
        for key, job in jobs.items():
            try:
                rows[key] = job.result()
                print(key, rows[key]["engines"]["interpreter"]["status"], flush=True)
            except Exception as e:
                for j in jobs.values():
                    j.cancel()
                raise RuntimeError(key) from e
    result = dict(rows=rows, programs=programs, tools=tools,
                  rejected={} if args.legacy else invalid(exe))
    require(programs == dict(compiler=digest(exe), orc=digest(jit)), "compiler changed")
    if args.json:
        args.json.write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")
    if args.compare:
        prior = recorded(args.legacy, args.first)
        if args.quick:
            prior["tools"] = {}
            for row in prior["rows"].values():
                row["hardware"] = {}
        compare(result, prior)
    print(len(rows), "cases,", len(result["rejected"]), "static rejections")


if __name__ == "__main__":
    main()
