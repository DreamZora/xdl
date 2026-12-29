"""Preserve direct, extracted-enable, no-enable and ABC results independently."""
from collections import Counter
import json
import re

from experiments.stage13.hardware import logic
from experiments.stage7a.runner import check_ports
from experiments.stage78lang.replay import bench, call, fingerprint, require
from experiments.stage92.mask.replay import FORMATS, run, simulate

# Never run opt on a dffunmap result before write_verilog: it can re-extract enables.
STEPS = {
    "generic": "synth -flatten -noabc",
    "unmap": "dffunmap",
    "abc": "design -load generic; abc -fast; clean",
    "abc_unmap": "dffunmap",
    "no_enable": "design -load raw; flatten; opt -nodffe -nosdff; techmap; opt -nodffe -nosdff; clean",
    "no_enable_abc": "abc -fast; clean",
}


def reference(w):
    return f"""module Check(
    input clk, rst, apply, input [{w-1}:0] data, mask, output mismatch
);
    wire [{w-1}:0] word;
    wire changed;
    PatchRegister dut(.clk(clk), .rst(rst), .apply(apply), .data(data), .mask(mask),
                      .word(word), .changed(changed));
    wire [{w-1}:0] updated = (mask & data) | (~mask & word);
    reg [{w-1}:0] next_word;
    reg next_changed;
    always @(posedge clk) begin
        next_word <= rst ? 0 : apply ? updated : word;
        next_changed <= !rst && apply && (updated != word);
    end
    assign mismatch = (word != next_word) || (changed != next_changed);
endmodule
"""


def build(work, cmd, fmt, notice):
    dut = "dut." + fmt
    (work / dut).write_text(run(work, *cmd, "--emit", fmt, notice=notice))
    script = [f"{FORMATS[fmt]} {dut}", "hierarchy -check -top PatchRegister", "proc",
              "check -assert", "write_verilog -noattr raw.v", "design -save raw"]
    for name, step in STEPS.items():
        script.extend([step, "check -assert", "scc -expect 0", f"write_verilog -noattr {name}.v",
                       f"write_json {name}.json"])
        if name == "generic":
            script.append("design -save generic")
    for name in STEPS:
        script.extend(["design -reset", f"read_json {name}.json", "read_verilog check.v",
                       "hierarchy -check -top Check", "proc", "flatten", "check -assert",
                       "sat -verify -seq 2 -prove-skip 1 -prove mismatch 0"])
    call(work, "yosys", "-qp", "; ".join(script))
    return dut if fmt in ("sv", "v") else "raw.v"


def differences(work, src, rows):
    raw = simulate(work, src, "PatchRegister")
    failures = []
    counts = Counter()
    for i, ((pins, expected), line) in enumerate(zip(rows, raw, strict=True), 1):
        actual = dict(zip(expected, line.split(), strict=True))
        for name, bits in actual.items():
            require(len(bits) == len(expected[name]) and not set(bits) - set("01x"), (src, i, bits))
            counts[name] += int(bits != expected[name])
        if actual != expected:
            failures.append(dict(event=i, pins=pins, expected=expected, actual=actual))
    return dict(events=len(failures), pins=dict(counts), first=failures[0] if failures else None,
                trace=fingerprint(raw))


def check_enables(module, text):
    wires = {name: desc["bits"] for name, desc in module["ports"].items()}
    cells = module["cells"].values()
    drivers = {c["connections"]["Y"][0]: c for c in cells if c["type"] == "$_AND_"}
    for i, q in enumerate(wires["word"]):
        ff, = [c for c in cells if c["type"] == "$_SDFFE_PP0P_" and c["connections"]["Q"] == [q]]
        pins = ff["connections"]
        require(pins["D"] == [wires["data"][i]] and pins["R"] == wires["rst"], i)
        select = drivers[pins["E"][0]]["connections"]
        require(set(select["A"] + select["B"]) == {wires["mask"][i], wires["apply"][0]}, i)
        require(re.search(rf"else if \(\w+\) stored\[{i}\] <= data\[{i}\];", text), i)


def hardware(work, cmd, w, rows, notice, form):
    inputs = dict(clk=1, rst=1, apply=1, data=w, mask=w)
    outputs = dict(word=w, changed=1)
    (work / "bench.v").write_text(bench(inputs, outputs, "PatchRegister", len(rows)))
    (work / "rows.txt").write_text("".join("".join(pins[k] for k in inputs) + "\n" for pins, _ in rows))
    (work / "check.v").write_text(reference(w))
    results = {}
    for fmt in FORMATS:
        raw = build(work, cmd, fmt, notice)
        direct = differences(work, raw, rows)
        require(not direct["events"], (fmt, raw, direct))
        stages = {}
        for name in STEPS:
            module = json.loads((work / f"{name}.json").read_bytes())["modules"]["PatchRegister"]
            check_ports(module, inputs, outputs)
            dffs = [c for c in module["cells"].values() if "DFF" in c["type"]]
            require(len(dffs) == w + 1 and all(c["connections"]["C"] == module["ports"]["clk"]["bits"]
                                              for c in dffs), (fmt, name))
            if name.startswith("no_enable"):
                # Both RTLIL exports already contain synchronous-reset cells.
                require(all(c["type"] in ("$_DFF_P_", "$_SDFF_PP0_")
                            and "E" not in c["connections"] for c in dffs), (fmt, name))
            if name.endswith("unmap"):
                require(all(c["type"] == "$_DFF_P_" for c in dffs), (fmt, name))
            if form == "reuse" and w == 8 and name == "generic":
                check_enables(module, (work / "generic.v").read_text())
            diff = differences(work, name + ".v", rows)
            if name in ("unmap", "no_enable"):
                require(not diff["events"], (fmt, name, diff))
            stages[name] = dict(costs=logic(module), differences=diff)
        results[fmt] = dict(direct=direct["trace"], binary_proofs=len(stages), stages=stages)
    return results
