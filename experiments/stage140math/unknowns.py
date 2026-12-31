"""Keep conservative word arithmetic separate from bit-level optimizations."""
import argparse
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.narrow_fix.levels import masks
from experiments.stage78lang.replay import bench, call, require
from experiments.stage92.mask.replay import FORMATS, simulate
from experiments.stage107.__main__ import write_rows

HERE = Path(__file__).resolve().parent


def answer(x):
    total = (x >> 3) + (x & 7)
    return f"{total:04b}{min(total, 7):03b}{int(total > 7)}"


def reference(pair):
    if "x" not in pair:
        result = answer(int(pair, 2))
        return result, result
    possible = [answer(x) for x in range(64) if all(c in (b, "x") for c, b in zip(pair, f"{x:06b}"))]
    bits = ["".join(set(column)) for column in zip(*possible)]
    return "x"*8, "".join(s if len(s) == 1 else "x" for s in bits)


def check(work, exe, root):
    key = "std" if (root / "std/numeric.xum").is_file() else "trial"
    src = (HERE / "pair.xum").read_text().replace("trial.numeric", key+".numeric")
    (work / "pair.xum").write_text(src)
    items = ["".join(p) for p in product("01x", repeat=6)]
    rows, expected = [], []
    for pair in items:
        val = masks(pair)
        rows.append(dict(inputs=dict(clk=0, rst=0, bits=val["value"], holes=63-val["known"])))
        expected.append(reference(pair))
    write_rows(work, rows, "events.jsonl")
    source_args = ["pair.xum", "--library-root", root]
    lines = call(work, exe, HERE / "cold.xum", "--lib", *source_args,
                 "--events", "events.jsonl", "--known-bits").splitlines()
    require(json.loads(lines.pop()) == dict(status="ok", events=len(rows), checked=0,
                                           engine="interpreter"), "summary")
    for i, (line, (ref, _)) in enumerate(zip(lines, expected, strict=True), 1):
        want = dict(total=masks(ref[:4]), limited=masks(ref[4:7]), clipped=masks(ref[7]))
        require(json.loads(line) == dict(event=i, after=want), (items[i-1], line, ref))
    inputs = dict(bits=6)
    outputs = dict(total=4, limited=3, clipped=1)
    (work / "bench.v").write_text(bench(inputs, outputs, "pair", len(rows)))
    (work / "rows.txt").write_text("\n".join(items)+"\n")
    summary = {}
    for fmt, read in FORMATS.items():
        source = "dut."+fmt
        (work / source).write_text(call(work, exe, *source_args, "--emit", fmt))
        call(work, "yosys", "-qp", f"{read} {source}; hierarchy -check -top pair; proc; "
             "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; "
             "write_verilog -noattr net.v")
        for step, dut in (("raw", source if fmt in ("v", "sv") else "raw.v"), ("net", "net.v")):
            improved = 0
            for pair, (ref, allowed), line in zip(items, expected, simulate(work, dut, "pair"), strict=True):
                got = "".join(line.split())
                if (step == "raw" and fmt != "gates") or "x" not in pair:
                    require(got == ref, (fmt, step, pair, ref, got))
                else:
                    require(all(a in ("x", b) for a, b in zip(got, allowed, strict=True)),
                            (fmt, step, pair, allowed, got))
                improved += int(got != ref)
            summary[fmt+"_"+step] = improved
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("compiler", type=Path)
    p.add_argument("--library-root", type=Path, default=HERE / "lib")
    args = p.parse_args()
    with TemporaryDirectory() as tmp:
        print(check(Path(tmp), args.compiler.resolve(strict=True), args.library_root.resolve(strict=True)))
