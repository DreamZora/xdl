"""Replay exactly the same explicit events on independent raw and synthesized outputs."""
import json

from ..stage7a.runner import check_ports
from ..stage8a.tracking import DIRECT
from ..stage13.hardware import logic
from ..syntax.check import packed
from ..syntax.verify_rtl import run, check_language, write_dut, yosys_read
from . import require, checksum


def bench(case, count):
    inputs = [f"logic [{w-1}:0] {name};" for name, w in case.inputs.items()]
    outputs = [f"wire [{w-1}:0] {name};" for name, w in case.outputs.items()]
    ports = ", ".join(case.inputs)
    values = ", ".join(case.outputs)
    width = sum(case.inputs.values())
    return f"""module tb;
  {" ".join(inputs)}
  {" ".join(outputs)}
  logic [{width-1}:0] samples [0:{count-1}];
  integer i;
  Strip dut(.*);
  initial begin
    $readmemb("inputs.bin", samples);
    for (i = 0; i < {count}; i = i+1) begin
      {{{ports}}} = samples[i];
      #1;
      $display("%b", {{{values}}});
    end
    $display("DONE");
  end
endmodule
"""


def trial(work, design, target, text, records, fault):
    work.mkdir()
    if target in DIRECT:
        (work / "dut.il").write_text(text)
        read = "read_rtlil dut.il"
        raw = "raw.v"
    else:
        write_dut(work, text, target)
        read = yosys_read(target)
        raw = "dut." + target
    start = read + "; hierarchy -check -top Strip; "
    run(work, "yosys", "-qp", start + "proc; check -assert; write_json raw.json; "
        "write_verilog -noattr raw.v")
    # Run synthesis in a new process. Observing the raw HDL must not affect its cost.
    run(work, "yosys", "-qp", start + "synth -top Strip -flatten -noabc; check -assert; "
        "scc -expect 0; write_json mapped.json; write_verilog -noattr mapped.v")
    original, mapped = [json.loads((work / name).read_bytes())["modules"]["Strip"]
                        for name in ("raw.json", "mapped.json")]
    for module in (original, mapped):
        check_ports(module, design.inputs, design.outputs)
    if target == "gates":
        require(all(len(pin) == 1 for cell in original["cells"].values()
                    for pin in cell["connections"].values()), "wide gate pin")
    cost = logic(mapped)
    state = sum(len(c["connections"].get("Q", ())) for c in original["cells"].values())
    require(state == cost["flops"] == design.state_bits, "wrong state width")
    if target in DIRECT:
        check_language(work, "v", "raw")
    check_language(work, "v", "mapped")
    observations = [r["expect"] for r in records]
    if fault:
        index, _, name, expected, actual = fault
        require(len(records) == index * 2 and expected != actual and
                expected == observations[-1][name], "wrong fault position")
        observations[-1] = dict(observations[-1], **{name: actual})
    outputs = [packed(design.outputs, view) for view in observations]
    (work / "inputs.bin").write_text("".join(packed(design.inputs, r["inputs"]) + "\n"
                                            for r in records))
    (work / "tb.sv").write_text(bench(design, len(records)))
    for filename in (raw, "mapped.v"):
        run(work, "iverilog", "-g2012", "-o", "sim", "-s", "tb", filename, "tb.sv")
        lines = run(work, "vvp", "sim", timeout=180).splitlines()
        for i, (got, want) in enumerate(zip(lines, outputs + ["DONE"], strict=True), 1):
            require(got == want, f"{target} {filename} event {i} got {got}, expected {want}")
    return dict(sha256=checksum(text.encode()), bytes=len(text.encode()), events=len(records),
                observations=checksum(("\n".join(outputs)+"\n").encode()), **cost)
