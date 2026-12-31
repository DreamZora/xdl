"""Check registered read_new RTLIL before and after opt_dff with independent vectors."""

import argparse
from itertools import product
import json
from pathlib import Path
from shutil import which

from ..stage7d.measure import version
from ..stage33b.__main__ import digest, run
from ..stage36c import require
from ..stage36d.replay import four_source, MODES
from . import expected, SHAPES, stimuli

HERE = Path(__file__).resolve().parent


def export(work, compiler, module, width, depth):
    il = module+".il"
    run(work, compiler, "Ram.xum", "-P", f"W={width}", "-P", f"D={depth}",
        "--emit", "rtlil", "-o", il)
    for suffix, passes in (("", ""), ("FF", "opt_dff; ")):
        name = module+suffix
        run(work, "yosys", "-qp", f"read_rtlil {il}; {passes}rename Ram {name}; "
            f"check -assert; write_verilog -noattr {name}.v")
        run(work, "iverilog", "-g2001", "-tnull", name+".v")


def replay(work, baseline, candidate, mode, writes, width, depth):
    work.mkdir()
    text = four_source(mode)
    if writes == "whole":
        text = text.replace("wdata, we, mask)", "wdata, we)")
    (work/"Ram.xum").write_text(text)
    export(work, baseline, "Base", width, depth)
    export(work, candidate, "Trial", width, depth)
    require(digest(work/"Base.il") != digest(work/"Trial.il"), "missing RTLIL candidate")
    require("if (re) result <=" in (work/"BaseFF.v").read_text(), "missing feedback mux rewrite")
    unknown = differences = carried = 0
    first_unknown = None
    rows = stimuli(mode, writes, width, depth)
    with (work/"rows.bin").open("w") as out:
        for n, (pins, pre, post, held, updated) in enumerate(expected(mode, writes, width, depth, rows), 1):
            out.write("".join(pins)+pre+post+held+updated+"\n")
            if pins[1] in "xz":
                unknown += 1
                first_unknown = first_unknown or n
            elif post != updated:
                require(pins[1] == "0" and pre != held, "difference without an unknown read")
                carried += 1
            differences += post != updated
    require(unknown > 0 and differences > 0, "missing unknown-read counterexample")
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", f"-Ptb.N={n}", f"-Ptb.W={width}",
        f"-Ptb.A={max(1, (depth-1).bit_length())}", f"-Ptb.FALL={int(mode == 'falling')}",
        HERE/"check.sv", "Base.v", "BaseFF.v", "Trial.v", "TrialFF.v")
    log = run(work, "vvp", "sim")
    (work/"trace.log").write_text(log)
    lines = log.splitlines()
    require(len(lines) == 4 and lines[-1] == f"checked {n} {unknown} {differences}", log[:500])
    first = {}
    for line in lines[:-1]:
        name, cycle, ref, actual = line.split()
        first[name] = dict(cycle=int(cycle), expected=ref, actual=actual)
    require(first["no_hold"] == dict(cycle=2, expected="x"*width, actual="1"*width)
            and first["ignore_x"] == dict(cycle=4, expected="x"*width, actual="1"*width)
            and first["opt_dff"] == dict(cycle=first_unknown,
                                         expected="x"*width, actual="1"*width), first)
    hashes = {p.name: digest(p) for p in work.iterdir() if p.name != "sim"}
    return dict(cycles=n, unknown_re=unknown, different_post=differences,
                carried=carried, first=first, sha256=hashes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    baseline, candidate = (path.resolve(strict=True) for path in (args.baseline, args.candidate))
    out = args.out.resolve()
    out.mkdir(parents=True)
    binaries = dict(baseline=digest(baseline), candidate=digest(candidate))
    require(binaries["baseline"] != binaries["candidate"], "identical compilers")
    tools = {name: dict(version=version(name, "-V"), sha256=digest(Path(which(name))))
             for name in ("iverilog", "vvp", "yosys")}
    cases = {}
    for mode, writes, (width, depth) in product(MODES, ("mask", "whole"), SHAPES):
        name = f"{mode}-{writes}-{width}x{depth}"
        result = replay(out/name, baseline, candidate, mode, writes, width, depth)
        cases[name] = result
        print(name, result["cycles"], result["unknown_re"], result["different_post"], flush=True)
    require(binaries == dict(baseline=digest(baseline), candidate=digest(candidate)), "compiler changed")
    report = dict(compilers=binaries, tools=tools, cases=cases, bench=digest(HERE/"check.sv"))
    (out/"results.json").write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    if args.compare:
        prior = json.loads((HERE/"results.json").read_bytes())
        print("different compiler builds", [k for k, v in prior.pop("compilers").items() if binaries[k] != v])
        report.pop("compilers")
        require(report == prior, "different 39a four-state outputs or tools")


if __name__ == "__main__":
    main()
