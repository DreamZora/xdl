"""Replay only UART input pins in Icarus and inspect each DUT in Yosys."""

import json
from pathlib import Path
import re

from ..stage7a.runner import check_hierarchy, check_ports
from ..syntax.check import packed
from ..syntax.verify_rtl import run, write_dut, yosys_read

INPUTS = dict(rst=1, valid_in=1, data_in=8)
FIFO = "Fifo2$W$8"

# The testbench has no access to the FIFO, TX state or reference outputs.
TB = """module tb;
    localparam N = @COUNT@;
    reg clk, rst, valid_in;
    reg [7:0] data_in;
    wire ready_in, tx;
    reg [1:0] old_pins;
    reg [9:0] inputs [0:N-1];
    integer i;
    UartTx dut(.clk(clk), .rst(rst), .valid_in(valid_in), .data_in(data_in),
               .ready_in(ready_in), .tx(tx));
    initial begin
        $readmemb("inputs.bin", inputs);
        clk = 0;
        for (i = 0; i < N; i = i + 1) begin
            {rst, valid_in, data_in} = inputs[i];
            #1; old_pins = {ready_in, tx};
            clk = 1;
            #1; $display("%0d %b%b%b", i + 1, old_pins, ready_in, tx);
            clk = 0;
            #1;
        end
        $display("DONE");
    end
endmodule
"""


def parse_trace(text, count):
    """Only the state before the initial synchronous reset is unspecified."""
    lines = text.splitlines()
    if count < 1 or len(lines) != count + 1 or lines[-1] != "DONE":
        raise ValueError(f"expected {count} RTL samples followed by DONE, got {len(lines)} lines")
    rows = []
    for i, line in enumerate(lines[:-1], 1):
        number, _, bits = line.partition(" ")
        pattern = r"[01xz]{2}[01]{2}" if i == 1 else r"[01]{4}"
        if number != str(i) or not re.fullmatch(pattern, bits):
            raise ValueError(f"invalid RTL sample {i}: {line!r}")
        before = (None, None) if i == 1 else (int(bits[0]), int(bits[1]))
        rows.append((*before, int(bits[2]), int(bits[3])))
    return rows


def check_structure(modules):
    check_hierarchy(modules, {"UartTx": {"queue": FIFO}, FIFO: {}}, netlist=True)
    top = modules["UartTx"]
    check_ports(top, dict(clk=1, **INPUTS), dict(ready_in=1, tx=1))
    check_ports(modules[FIFO], dict(clk=1, **INPUTS, ready_out=1),
                dict(ready_in=1, valid_out=1, data_out=8))
    connections = top["cells"]["queue"]["connections"]
    for pin in ("clk", "rst"):
        if connections[pin] != top["ports"][pin]["bits"]:
            raise ValueError(f"queue.{pin} not connected to UartTx.{pin}")


def synthesize(work, target):
    # Inspect hierarchy first. Flatten to count both modules' generic cells
    # without also counting the instance itself or its scope metadata.
    run(work, "yosys", "-q", "-p",
        f"{yosys_read(target)}; hierarchy -check -top UartTx; proc; check -assert; "
        "write_json hierarchy.json; flatten -noscopeinfo; synth -top UartTx -noabc; "
        "check -assert; write_json netlist.json; write_verilog -noattr mapped.v")
    check_structure(json.loads((work / "hierarchy.json").read_text())["modules"])
    modules = json.loads((work / "netlist.json").read_text())["modules"]
    if set(modules) != {"UartTx"}:
        raise ValueError(f"unexpected modules after flatten: {sorted(modules)}")
    cells = modules["UartTx"]["cells"].values()
    return dict(cells=len(cells), dffs=sum("DFF" in c["type"] for c in cells))


def prepare(work, inputs):
    if not inputs or inputs[0].get("rst") != 1:
        raise ValueError("UART stimuli must start with a reset")
    (work / "inputs.bin").write_text("".join(packed(INPUTS, row) + "\n" for row in inputs))
    (work / "tb.sv").write_text(TB.replace("@COUNT@", str(len(inputs))))

def simulate(work, source, count):
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", source, "tb.sv")
    return parse_trace(run(work, "vvp", "sim"), count)


def replay(work: Path, rtl: str, target: str, inputs: list[dict], *, synth=True):
    """Return (pre-ready, pre-tx, post-ready, post-tx) rows and synthesis counts."""
    prepare(work, inputs)
    write_dut(work, rtl, target)  # Parse the design alone in its own dialect.
    rows = simulate(work, f"dut.{target}", len(inputs))
    if not synth:
        return rows, {}
    stats = synthesize(work, target)
    mapped = simulate(work, "mapped.v", len(inputs))
    for sample, (a, b) in enumerate(zip(rows, mapped, strict=True), 1):
        if a != b:
            raise ValueError(f"mapped sample {sample} differs from {target}: {b} vs {a}")
    return rows, dict(**stats, mapped_samples=len(mapped))
