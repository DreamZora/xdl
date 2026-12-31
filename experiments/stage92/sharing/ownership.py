"""Compare joint and independent requirements using only existing Xumi mechanisms."""
import argparse
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from experiments.stage91.composition import FIXTURE, REG, STAGE, TOP
from . import HERE, POINTS, stimuli
from .__main__ import cold, request
from .hardware import hardware
from .layout import BAND, EDIT, WINDOW, prepare, render, replace, same, shared


def replay(root, compiler, suite, params, *, inclusive=False, independent=False, stage_pins=None):
    req, rows = request(root, suite, params, inclusive=inclusive)
    if independent:
        # The sensor accepts the high endpoint. The address decoder never does.
        rows = list(stimuli(suite, params, inclusive=True, missed=True))
        (root / req["sim"]).write_text("".join(json.dumps(row) + "\n" for row in rows))
    result = cold(compiler, root, req)
    same(result["trace"][-1]["checked"], len(rows), "interpreter samples")
    art = result["artifacts"]
    stats = hardware(root, suite, params, rows, art)
    if suite == "pipe":
        net = art["netmap"]
        first = "Top.u$gen$0"
        stage = net["definitions"][net["paths"][first]]
        owner = net["definitions"][net["paths"][first + ".bank"]]
        same(len(stage.get("interface_pins", {})), stage_pins, "internal interface metadata")
        same("saved" in owner["signals"], True, "original register path")
        stats["paths"] = sorted(net["paths"])
    return art["signature"], [row["after"] for row in result["trace"][:-1]], stats


def endpoint(root, compiler):
    shared_root, independent = root / "shared", root / "independent"
    prepare(shared_root, "monitor", True)
    replace(shared_root / shared("range"), *EDIT["range"])
    for output in (BAND, WINDOW):
        for check in (False, True):
            render(shared_root, "monitor", compiler, output, check)
    prepare(independent, "monitor", False)
    replace(independent / BAND, *EDIT["range"])
    params = dict(W=3)
    a, joint, _ = replay(shared_root, compiler, "monitor", params, inclusive=True)
    b, separate, _ = replay(independent, compiler, "monitor", params, independent=True)
    same(a, b, "both specifications have the same top signature")
    for independent_policy in (False, True):
        rows = stimuli("monitor", params)
        expected = []
        for row in rows:
            pins = row["inputs"]
            lo, hi, addr = pins["lo"], pins["hi"], pins["addr"]
            hit = lo <= addr < hi if independent_policy else lo <= addr <= hi
            expected.append(dict(alarm=int(not lo <= pins["sample"] <= hi),
                                 hit=int(hit), offset=addr - lo if hit else 0))
        same(len(expected), 4096, "3-bit exhaustive combinations")
        counts = [sum(x != y for x, y in zip(trace, expected, strict=True))
                  for trace in (joint, separate)]
        same(counts, [288, 0] if independent_policy else [0, 288], "joint and independent policies")
        print("sensor only" if independent_policy else "both consumers", len(expected), "mismatches", counts)


def private_range(root, compiler):
    original, private = root / "original", root / "private"
    prepare(original, "monitor", False)
    copytree(original, private)
    folder = (private / BAND).parent
    replace(folder / "devices.xum", "}", '    private InRange from "InRange.xum"\n}')
    helper = folder / "InRange.xum"
    helper.write_text("""module InRange[W:pos=3](in x:uint[W], in lower:uint[W], in upper:uint[W], out yes:bit) {
    drive yes=(x>=lower) & (x<upper)
}
""")
    for filename, x, lo, hi in ((BAND, "reading", "lo", "hi"), (WINDOW, "addr", "base", "limit")):
        source = private / filename
        fn = next(line for line in source.read_text().splitlines() if "fn inside" in line)
        replace(source, fn, f"    inst r=InRange[W=W](x={x}, lower={lo}, upper={hi})")
        replace(source, f"inside({x},{lo},{hi})", "r.yes")
    for inclusive in (False, True):
        if inclusive:
            for file in (original / BAND, original / WINDOW, helper):
                replace(file, *EDIT["range"])
        for params in POINTS["monitor"]:
            baseline, candidate = (replay(d, compiler, "monitor", params, inclusive=inclusive)
                                   for d in (original, private))
            same(candidate, baseline, "private module vs repeated local function")
            print("private", params, inclusive, candidate[-1])


def pipeline(root, compiler):
    plain, fields = root / "plain", root / "fields"
    for d in (plain, fields):
        copytree(FIXTURE, d)
    wrappers = HERE.parent / "wrappers"
    copyfile(wrappers / "merged/Top.xum", fields / TOP)
    copyfile(wrappers / "fields/Register.xum", fields / REG)
    # Retain the bank instance and the original clock and reset boundary.
    (fields / STAGE).write_text("""import parts.regbank as R
module Stage[W:pos=3](in clk:clock, in rst:bit,
    in a_valid:bit, in a_data:uint[W], out a_ready:bit,
    out b_valid:bit, out b_data:uint[W], in b_ready:bit
) {
    sync rising(clk) reset high(rst) {
        inst bank=R.Register[W=W](clk=clk, rst=rst, load=b_ready,
            d_valid=a_valid, d_data=a_data)
        drive b_valid=bank.q_valid
        drive b_data=bank.q_data
        drive a_ready=b_ready
    }
}
""")
    for params in POINTS["pipe"]:
        baseline = replay(plain, compiler, "pipe", params, stage_pins=6)
        candidate = replay(fields, compiler, "pipe", params, stage_pins=0)
        same(candidate, baseline, "field ports vs repeated records and interfaces")
        print("fields", params, candidate[-1])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    compiler = parser.parse_args().compiler.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        for case in (endpoint, private_range, pipeline):
            case(Path(tmp), compiler)


if __name__ == "__main__":
    main()
