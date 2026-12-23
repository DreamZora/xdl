"""Check edge sampling, enable/priority, and level-sensitive storage with Icarus."""

from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from .frontend import compile_source
from .verify_rtl import ROOT, run


def edge_bench(mode):
    # Exhaust control/data combinations on adjacent rising and falling edges.
    q = 0
    calls = []
    for pair in product(range(8), repeat=2):
        for edge, inputs in zip(("rising", "falling"), pair):
            old = q
            rst_n, enable, d = (inputs >> 2, (inputs >> 1) & 1, inputs & 1)
            if mode in (edge, "both"):
                if not rst_n:
                    q = 0
                elif enable:
                    q = d
            calls.append(f"half_cycle(3'b{inputs:03b}, {old}, {q});")
    return """
module tb;
    logic clk = 0, rst_n = 0, enable = 1, d = 1;
    wire q;
    EdgeSample dut(.*);

    task half_cycle(input logic [2:0] pins, input logic prior, updated);
        {rst_n, enable, d} = pins;
        #1;
        if (q !== prior)
            $fatal(1, "t=%0t between edges: q=%b expected=%b", $time, q, prior);
        clk = !clk;
        #1;
        if (q !== updated)
            $fatal(1, "t=%0t clk=%b rst_n/en/d=%b q=%b expected=%b",
                   $time, clk, pins, q, updated);
    endtask

    initial begin
        #1; clk = 1; #1; clk = 0; #1;
        if (q !== 0) $fatal(1, "reset must beat enable");
""" + "\n".join(calls) + """
        $display("PASS");
        $finish;
    end
endmodule
"""


def latch_bench(mode):
    return f"""
module tb;
    localparam OPEN = {int(mode == "high")};
    logic gate, d;
    wire q;
    Transparent dut(.*);

    task sample(input logic level, data, expected);
        gate = level;
        d = data;
        #1;
        if (q !== expected)
            $fatal(1, "t=%0t gate=%b d=%b q=%b expected=%b", $time, gate, d, q, expected);
    endtask

    initial begin
        sample( OPEN, 1, 1);
        sample( OPEN, 0, 0);
        sample( OPEN, 1, 1);
        sample(!OPEN, 1, 1);
        sample(!OPEN, 0, 1);
        sample(!OPEN, 1, 1);
        sample(!OPEN, 0, 1);
        sample( OPEN, 0, 0);
        sample(!OPEN, 0, 0);
        sample(!OPEN, 1, 0);
        sample( OPEN, 1, 1);
        $display("PASS");
        $finish;
    end
endmodule
"""


def verify(work, mode, design):
    latch = mode in ("high", "low")
    if mode == "both":
        try:
            design.rtl()
        except ValueError as exc:
            if "E_TARGET" not in str(exc):
                raise
        else:
            raise AssertionError("both-edge synthesis should fail with E_TARGET")
        rtl = design.rtl(simulation=True)
    else:
        rtl = design.rtl()
    (work / "dut.sv").write_text(rtl)
    (work / "tb.sv").write_text(latch_bench(mode) if latch else edge_bench(mode))
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", "dut.sv", "tb.sv")
    if "PASS" not in run(work, "vvp", "sim").splitlines():
        raise RuntimeError("simulation stopped before the last sample")
    if mode != "both":
        cell = {"high": "$_DLATCH_P_", "low": "$_DLATCH_N_"}.get(mode, "*DFF*")
        run(work, "yosys", "-q", "-p",
            f"read_verilog -sv dut.sv; synth -top {design.name} -noabc; "
            f"check -assert; select -assert-count 1 t:{cell}")


def phases(work):
    design = compile_source((ROOT / "examples/clocks/phases.xdl").read_text())
    (work / "dut.sv").write_text(design.rtl())
    (work / "tb.sv").write_text("""
module tb;
    logic clk = 0, a = 1, b = 1;
    wire a_q, b_q;
    TwoPhases dut(.*);
    initial begin
        #1; clk = 1; #1; if ({a_q,b_q} !== 2'b1x) $fatal(1, "premature capture");
        a = 0; #1; clk = 0; #1; if ({a_q,b_q} !== 2'b11) $fatal(1, "fall");
        b = 0; #1; clk = 1; #1; if ({a_q,b_q} !== 2'b01) $fatal(1, "rise");
        clk = 0; #1; if ({a_q,b_q} !== 2'b00) $fatal(1, "hold");
        $display("PASS");
    end
endmodule
""")
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", "dut.sv", "tb.sv")
    if "PASS" not in run(work, "vvp", "sim").splitlines():
        raise RuntimeError("incomplete phase test")
    run(work, "yosys", "-q", "-p",
        "read_verilog -sv dut.sv; synth -top TwoPhases -noabc; check -assert; "
        "select -assert-count 1 t:$_DFF_N_; select -assert-count 1 t:$_DFF_P_")
    print("phases: two independent registers with opposite active edges passed")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        phases(Path(tmp))
        for mode in ("rising", "falling", "both", "high", "low"):
            source = ROOT / "examples/clocks" / f"{mode}.xdl"
            verify(Path(tmp), mode, compile_source(source.read_text()))
            result = "synthesis rejected as expected" if mode == "both" else "synthesis passed"
            print(f"{mode}: simulation passed, {result}")
