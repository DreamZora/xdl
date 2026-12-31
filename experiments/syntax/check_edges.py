"""Check edge sampling, enable/priority, and level-sensitive storage with Icarus."""

from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from .check import run_tb
from .frontend import compile_source
from .verify_rtl import ROOT, run, target_arg, write_dut, yosys_read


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


def verify(work, mode, design, target="sv"):
    latch = mode in ("high", "low")
    if mode == "both":
        try:
            design.rtl(target=target)
        except ValueError as exc:
            if "E_TARGET" not in str(exc):
                raise
        else:
            raise AssertionError("both-edge synthesis should fail with E_TARGET")
        rtl = design.rtl(simulation=True, target=target)
    else:
        rtl = design.rtl(target=target)
    write_dut(work, rtl, target)
    (work / "tb.sv").write_text(latch_bench(mode) if latch else edge_bench(mode))
    run_tb(work, target)
    if mode != "both":
        cell = {"high": "$_DLATCH_P_", "low": "$_DLATCH_N_"}.get(mode, "*DFF*")
        run(work, "yosys", "-q", "-p",
            f"{yosys_read(target)}; synth -top {design.name} -noabc; "
            f"check -assert; select -assert-count 1 t:{cell}")


PHASES_TB = """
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
"""


def phases(work, target="sv"):
    design = compile_source((ROOT / "examples/clocks/phases.xum").read_text())
    write_dut(work, design.rtl(target=target), target)
    (work / "tb.sv").write_text(PHASES_TB)
    run_tb(work, target)
    run(work, "yosys", "-q", "-p",
        f"{yosys_read(target)}; synth -top TwoPhases -noabc; check -assert; "
        "select -assert-count 1 t:$_DFF_N_; select -assert-count 1 t:$_DFF_P_")
    print("phases: two independent registers with opposite active edges passed")


def main(target="sv"):
    with TemporaryDirectory() as tmp:
        phases(Path(tmp), target)
        for mode in ("rising", "falling", "both", "high", "low"):
            source = ROOT / "examples/clocks" / f"{mode}.xum"
            verify(Path(tmp), mode, compile_source(source.read_text()), target)
            result = "synthesis rejected as expected" if mode == "both" else "synthesis passed"
            print(f"{mode}: simulation passed, {result}")


if __name__ == "__main__":
    main(target_arg(__doc__))
