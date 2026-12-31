"""Run the current XNarrow assessment. Lock and held-out pack have separate entry points."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from xumi_tools.coverage import require
from ..narrow_fix import BEFORE, CURRENT
from ..stage7d.measure import digest, version
from ..stage17 import TARGETS
from . import HERE, DEV
from .limits import limits
from .paired import paired
from .projects import ARMS, TOPS, projects


def validate(data):
    require(set(data["projects"]) == set(TOPS), "missing application")
    for top, cases in data["projects"].items():
        require(set(cases) == set(ARMS), top)
        base = cases["direct"]
        for mode, row in cases.items():
            require(row["vectors"] == base["vectors"] and row["fault"]["first"] == base["fault"]["first"],
                    f"{top}/{mode}: changed stimulus or fault")
            require(set(row["hardware"]) == set(TARGETS), top)
            for fmt, cost in row["hardware"].items():
                require(cost["flops"] == base["hardware"][fmt]["flops"], "state changed")
                if top == "Fft4":
                    require(cost["cells"] == (1328 if fmt == "gates" else 1816), "FFT regression")
    require(data["limits"]["truncation"]["first_difference"] == [129,"after","saturated",127,128],
            "wrong truncation failure")


def tools(compiler, orc):
    return dict(compiler=digest(compiler), orc=digest(orc), current=digest(CURRENT), before=digest(BEFORE),
                yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", required=True, type=Path)
    cli.add_argument("--orc", required=True, type=Path)
    cli.add_argument("--out", required=True, type=Path)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    orc = args.orc.resolve(strict=True)
    stamps = tools(compiler, orc)
    if args.compare:
        require(stamps["compiler"] == DEV, "expected stage 80 development binary")
    out = args.out.resolve()
    out.mkdir(parents=True)
    with ThreadPoolExecutor(2) as pool:
        jobs = pool.submit(projects, compiler, orc, out)
        report = dict(tools=stamps, paired=paired(out, compiler, orc), limits=limits(compiler, orc),
                      projects=jobs.result())
    require(stamps == tools(compiler, orc), "tools or source changed")
    body = json.dumps(report, sort_keys=True, indent=2)+"\n"
    (out/"results.json").write_text(body)
    validate(json.loads(body))
    if args.compare:
        require(body == (HERE/"results.json").read_text(), "changed result")
    print("XNarrow verified", out)


if __name__ == "__main__":
    main()
