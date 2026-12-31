"""Replay the arithmetic library and compare two unmodified project references."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from experiments.legacy_release import ROOT as V1
from ..rtl_map.audit import require
from ..stage7d.measure import digest
from ..syntax.verify_rtl import ROOT
from . import cases
from .runner import FAULTS, HERE, LIB, MATH, boundaries, run


def jobs():
    for case in cases():
        yield case, "library"
        if case.name in ("Alu32", "Fft4", "Saturate"):
            yield case, "explicit"
        if case.name == "Fft4":
            yield case, "wide"
        for name, (key, *_) in FAULTS.items():
            if case.key == key:
                yield case, name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT/"target/release/xumi")
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    orc = args.orc.resolve(strict=True) if args.orc else None
    tools = dict(compiler=digest(exe), orc=digest(orc) if orc else None)
    members = {name: digest(V1/LIB/(name+".xdl")) for name in ("math", *MATH)}
    result = dict(tools=tools, library=members, errors=boundaries(exe, orc), cases={})

    def task(pair):
        case, variant = pair
        key = case.key+"/"+variant
        row = run(exe, orc, case, variant, args.quick)
        print(key, row["engines"], flush=True)
        return key, row

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        result["cases"].update(pool.map(task, jobs()))
    if args.json:
        args.json.write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")
    if args.compare:
        saved = json.loads((ROOT/HERE/"results.json").read_bytes())
        saved["tools"] = tools
        if not orc:
            saved["errors"].pop("orc")
        for row in saved["cases"].values():
            if args.quick:
                row["cost"] = {}
            if not orc:
                row["engines"].pop("orc")
        require(saved == result, "arithmetic record changed")


if __name__ == "__main__":
    main()
