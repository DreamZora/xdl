"""Replay the orientation holdout against the original compiler and the frozen probe."""
import argparse
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage91.types.check import FORMATS, bits, equal, replay, run, testbench
from ..edit.check import simulate
from .oracle import FAULTS, faulty, vectors

HERE = Path(__file__).resolve().parent
SOURCE = "orientation.xum"
INPUTS = dict(ax=3, ay=3, bx=2, by=2)
OUTPUTS = dict(xy=5, yx=5, ccw=1, cw=1)


def hardware(work, cli, rows):
    # The bench enumerates packed input bits in ascending order; keep each row's input key.
    expected = sorted(bits(row["inputs"], INPUTS) + " " + bits(row["expect"], OUTPUTS)
                      for row in rows)
    costs = {}
    for fmt in FORMATS:
        run(work, *cli, "--emit", fmt, "-o", "source")
        if fmt in ("sv", "v"):
            reader = "read_verilog -sv" if fmt == "sv" else "read_verilog"
            source = "source"
            run(work, "iverilog", "-g2012" if fmt == "sv" else "-g2001", "-tnull", source)
        else:
            reader = "read_rtlil"
            source = "raw.v"
            run(work, "yosys", "-qp", "read_rtlil source; write_verilog -noattr raw.v")
        replay(work, source, "2012" if fmt == "sv" else "2001", expected)
        run(work, "yosys", "-qp", f"{reader} source; synth -top orientation -flatten -noabc; "
            "check -assert; scc -expect 0; write_verilog -noattr mapped.v; write_json cells.json")
        replay(work, "mapped.v", "2005", expected)
        cells = json.loads((work / "cells.json").read_text())["modules"]["orientation"]["cells"]
        types = [c["type"] for c in cells.values() if c["type"] != "$scopeinfo"]
        equal(any("DFF" in t or "LATCH" in t for t in types), False, fmt)
        costs[fmt] = len(types)
    return costs


def first_difference(good, bad):
    for i, (left, right) in enumerate(zip(good, bad, strict=True), 1):
        for pin in OUTPUTS:
            want, actual = left["expect"][pin], right["expect"][pin]
            if want != actual:
                return dict(sample=i, inputs=left["inputs"], pin=pin, expected=want, actual=actual)
    raise ValueError("undetected fault")


def rejected(work, exe):
    request = json.dumps(dict(version=1, top=SOURCE)) + "\n"
    reply = json.loads(run(work, exe, "--session-v1", stdin=request, status=1))
    diag = reply["diagnostic"]
    equal(diag["code"], "E_TYPE", "unsigned")
    equal(diag["primary"], dict(file=SOURCE, line=5, column=18, end_column=20), "unsigned")
    equal("product operands must be uint" in diag["message"], True, diag)
    return dict(code=diag["code"], at=diag["primary"], message=diag["message"])


def grade(work, exe, style, rows):
    source = (HERE / style / SOURCE).read_text()
    cli = [exe, SOURCE]
    (work / SOURCE).write_text(source)
    sig = json.loads(run(work, *cli, "--emit", "signature"))
    num = "sint" if style == "typed" else "uint"
    for side, ports in (("inputs", INPUTS), ("outputs", OUTPUTS)):
        equal({pin: desc["type"] for pin, desc in sig[side].items()},
              {pin: f"{num}[{w}]" if w > 1 else "bit" for pin, w in ports.items()}, side)
    equal(simulate(work, cli, rows), None, style)
    result = dict(combinational=hardware(work, cli, rows), faults={})
    for fault, (before, after) in FAULTS.items():
        if style == "typed" and fault == "tie":
            before, after = "p > q", "p >= q"
        equal(source.count(before), 1, fault)
        (work / SOURCE).write_text(source.replace(before, after))
        if style == "typed" and fault == "unsigned":
            result["faults"][fault] = rejected(work, exe)
            continue
        corrupt = list(faulty(rows, fault))
        first = first_difference(rows, corrupt)
        equal(simulate(work, cli, corrupt), None, (style, fault))
        hardware(work, cli, corrupt)
        result["faults"][fault] = first
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, default="target/stage94/xumi/target/release/xdl")
    parser.add_argument("--compiler", type=Path, default="target/stage95signed/probe/target/release/xdl")
    parser.add_argument("--print", action="store_true", help="print fresh results instead of comparing")
    args = parser.parse_args()
    rows = list(vectors())
    equal(len({bits(row["inputs"], INPUTS) for row in rows}), 1024, "input coverage")
    coverage = Counter("ccw" if out["ccw"] else "cw" if out["cw"] else "degenerate"
                       for out in (r["expect"] for r in rows))
    report = dict(samples=len(rows), coverage=coverage)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "tb.v").write_text(testbench("orientation", INPUTS, OUTPUTS))
        report["plain"] = grade(work, args.baseline.resolve(strict=True), "plain", rows)
        report["typed"] = grade(work, args.compiler.resolve(strict=True), "typed", rows)
    if args.print:
        print(json.dumps(report, indent=2))
    else:
        equal(report, json.loads((HERE / "results.json").read_text()), "orientation")
        print("orientation: both designs passed, 1024 inputs each; all six mutations detected")


if __name__ == "__main__":
    main()
