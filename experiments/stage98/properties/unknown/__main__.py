"""Compare original Xumi outputs to separate enable and LUT simulation views."""

import argparse
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import bench, call, compare, require
from experiments.stage92.mask.replay import FORMATS, events, simulate
from experiments.stage92.maskedit.__main__ import interpreted
from experiments.stage92.maskedit.hardware import check_enables, reference
from experiments.stage92.maskedit.test_maskedit import optimistic_hold
from . import ARCHIVE, HERE, ROOT, STDLIB, vectors

# No opt after expanding enables: an optimization can re-extract them.
STAGES = {
    "generic": "synth -flatten -noabc; design -save generic",
    "generic_dff": "dffunmap",
    "lut": "design -load generic; abc -lut 4; clean; design -save lut",
    "lut_dff": "dffunmap",
    "lut_mux": "design -load lut; lut2mux",
    "lut_both": "dffunmap",
}
UNIT_MITER = """module Check(input [7:0] prior, replacement, mask, output mismatch);
    wire [7:0] merged;
    wire changed;
    Unit u(prior, replacement, mask, merged, changed);
    wire [7:0] ideal = (mask & replacement) | (~mask & prior);
    assign mismatch = merged != ideal || changed != (ideal != prior);
endmodule
"""


def check_reference(work, exe, top, rows):
    flags = ["--library-root", STDLIB]
    cmd = [exe, HERE / (top + ".xum"), *flags]
    sources = json.loads(call(work, *cmd, "--emit", "sources"))
    module, = [m for m in sources["files"] if m["name"] == "mask_merge"]
    require(module["key"] == "std.bits" and module["path"] == str(STDLIB / "std/mask_merge.xum"), module)
    if top == "PatchRegister":
        interpreted(work, exe, 8, cmd[1], flags, rows, False)
        prefix = (work / "stimuli.jsonl").read_text().splitlines()[:8]
    else:
        samples = [(list(inputs.values()), outputs) for inputs, outputs in rows]
        events(work, [exe, HERE / "Unknown.xum", *flags], samples, 8)
        prefix = (work / "inputs.jsonl").read_text().splitlines()[2:3]
    require([json.loads(s) for s in prefix] ==
            [json.loads(s) for s in (HERE / (top + ".jsonl")).read_text().splitlines()], top)
    return cmd


def build(work, top, fmt, cmd):
    dut = "dut." + fmt
    (work / dut).write_text(call(work, *cmd, "--emit", fmt))
    seq = top == "PatchRegister"
    (work / "miter.v").write_text(reference(8) if seq else UNIT_MITER)
    script = [f"{FORMATS[fmt]} {dut}", f"hierarchy -check -top {top}", "proc", "check -assert",
              "write_verilog -noattr raw.v"]
    stages = STAGES if seq else ("generic", "lut", "lut_dff", "lut_mux")
    for name in stages:
        script.extend([STAGES[name], "check -assert", "scc -expect 0",
                       f"write_verilog -noattr {name}.v", f"write_json {name}.json"])
    # Prove the binary behavior of each emitted netlist, including the simulation copies.
    steps = "-seq 2 -prove-skip 1" if seq else ""
    for name in stages:
        script.extend(["design -reset", f"read_verilog {name}.v miter.v",
                       "prep -flatten -top Check", "check -assert",
                       f"sat -verify {steps} -prove mismatch 0"])
    call(work, "yosys", "-qp", "; ".join(script))

    def cells(name):
        return json.loads((work / (name + ".json")).read_text())["modules"][top]

    if seq:
        generic = cells("generic")
        check_enables(generic, (work / "generic.v").read_text())
        require(all(ff["connections"]["C"] == generic["ports"]["clk"]["bits"]
                    for ff in generic["cells"].values() if "DFF" in ff["type"]), fmt)
    counts = {}
    for name in stages:
        kinds = Counter(c["type"] for c in cells(name)["cells"].values())
        lut = kinds["$lut"]
        enable = kinds["$_SDFFE_PP0P_"]
        require(bool(lut) == (name in ("lut", "lut_dff")), (fmt, name, kinds))
        require(enable == (8 if seq and name in ("generic", "lut", "lut_mux") else 0),
                (fmt, name, kinds))
        counts[name] = dict(luts=lut, enables=enable)
    return {"raw": dut if fmt in ("v", "sv") else "raw.v", **{k: k + ".v" for k in stages}}, counts


def measure(rows, observed):
    locations = compare(rows, observed)
    differences = Counter()
    events = 0
    for (_, expected), actual in zip(rows, observed, strict=True):
        events += int(expected != actual)
        for pin, bits in expected.items():
            for wanted, got in zip(bits, actual[pin], strict=True):
                require(got in "01x", got)
                if wanted != got:
                    differences["invented" if wanted == "x" else "lost" if got == "x" else "wrong"] += 1
    require(not differences["wrong"], locations)
    return dict(events=events, bit_errors=dict(differences), pins=locations)


def replay(work, exe, top):
    rows = vectors(top)
    cmd = check_reference(work, exe, top, rows)
    inputs, outputs = ({k: len(v) for k, v in item.items()} for item in rows[0])
    (work / "bench.v").write_text(bench(inputs, outputs, top, len(rows)))
    (work / "rows.txt").write_text("".join("".join(ins.values()) + "\n" for ins, _ in rows))
    reports = {}
    for fmt in FORMATS:
        sources, counts = build(work, top, fmt, cmd)
        traces = {}
        for name, source in sources.items():
            lines = simulate(work, source, top)
            traces[name] = [dict(zip(outputs, line.split(), strict=True)) for line in lines]
        summary = {k: measure(rows, values) for k, values in traces.items()}
        require(not summary["raw"]["events"], (fmt, top, summary["raw"]))
        if top == "PatchRegister":
            require(traces["generic"] == traces["lut_mux"] == list(optimistic_hold()), fmt)
            require(traces["generic_dff"] == traces["lut_both"] == traces["raw"], fmt)
            require(summary["lut_dff"]["events"] > 0, fmt)
        else:
            require(traces["generic"] == traces["lut_mux"] == traces["raw"], fmt)
            require(traces["lut_dff"] == traces["lut"] and summary["lut"]["events"] > 0, fmt)
            require(set(summary["lut"]["bit_errors"]) == {"lost"}, fmt)
        reports[fmt] = dict(proofs=len(counts), cells=counts, differences=summary)
    # All four tested paths agree on the counts and first differences. Keep one table.
    require(all(row == reports["v"] for row in reports.values()), reports)
    return dict(observations=len(rows), formats=list(reports), per_format=reports["v"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    result = {}
    with TemporaryDirectory() as tmp:
        for top in ("PatchRegister", "Unit"):
            result[top] = replay(Path(tmp), exe, top)
    if args.compare:
        require(json.loads(ARCHIVE.read_text()) == result, "F65 observations differ from archive")
    else:
        print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
