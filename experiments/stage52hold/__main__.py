"""Rebuild two independent holdout projects without changing their first submissions."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from shutil import which

from ..stage33b.__main__ import digest
from ..stage39c import require
from ..stage45ai.hardware import FORMATS
from . import HERE, STYLES, case_name, replay
from .checks import check_structure, faults, sources
from .hardware import hardware, mapping
from .oracle import CASES


def identity(programs):
    return {name: digest(path) for name, path in programs.items()}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--compiler", type=Path, required=True)
    p.add_argument("--jit", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("--quick", action="store_true")
    p.add_argument("--compare", action="store_true")
    args = p.parse_args()
    if args.quick and args.compare:
        p.error("a partial run cannot verify the full archive")
    if args.out.exists():
        p.error("use a new output file")
    exe = args.compiler.resolve(strict=True)
    programs = dict(interpreter=exe, orc=args.jit.resolve(strict=True))
    report = dict(compilers=identity(programs), results={})
    if not args.quick:
        report["tools"] = identity({t: Path(which(t)) for t in ("yosys", "iverilog", "vvp")})
    first = json.loads((HERE/"first.json").read_bytes())
    jobs = {}
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for style in STYLES:
            expected = {Path(k).with_suffix(".xum").name: v for k, v in first["files"][style].items()}
            require(expected == sources(style), "edited first submission")
            cases = report["results"][style] = {}
            for top, params_list in CASES.items():
                for params in params_list:
                    key = case_name(top, params)
                    results = {e: replay(HERE/style, c, top, params, e) for e, c in programs.items()}
                    require(results == first["results"][style][key], "changed trace on "+key)
                    row = cases[key] = dict(graph=check_structure(top, params, style, exe), engines=results,
                                            faults=faults(style, top, params, programs))
                    print(style, key, results["interpreter"]["samples"], flush=True)
                    if not args.quick:
                        row.update(mapping(style, top, params, exe))
                        row["hardware"] = {}
                        for fmt in FORMATS:
                            jobs[style, key, fmt] = pool.submit(hardware, style, top, params, exe, fmt,
                                                               row["sources"][fmt])
        for (style, key, fmt), job in jobs.items():
            report["results"][style][key]["hardware"][fmt] = job.result()
    for key, plain in report["results"]["ordinary"].items():
        native = report["results"]["native"][key]
        require(plain["engines"] == native["engines"], "observations differ")
        require(plain["graph"]["registers"] == native["graph"]["registers"], "state differs")
        for fmt, m in plain.get("hardware", {}).items():
            require(native["hardware"][fmt]["trace"] == m["trace"], "different output pins")
    require(report["compilers"] == identity(programs), "changed compiler")
    with args.out.open("x") as file:
        file.write(json.dumps(report, indent=2, sort_keys=True)+"\n")
    if args.compare:
        previous = json.loads((HERE/"results.json").read_bytes())
        print("different builds", report.pop("compilers") != previous.pop("compilers"))
        require(report == previous, "input, trace, diagnostic, tool or hardware changed")


if __name__ == "__main__":
    main()
