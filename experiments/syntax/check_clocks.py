"""Exercise LevelBridge at both edges and while clocks are stopped."""

from pathlib import Path
from tempfile import TemporaryDirectory

from .frontend import compile_source
from .verify_rtl import ROOT, run


TB = """
module tb;
    logic clk_src = 0, clk_dst = 1;
    logic rst_src = 1, rst_dst_n = 1, data_in = 1;
    wire held_out, seen_out;
    LevelBridge dut(.*);

    task sample(input logic held, seen);
        #1;  // Observe after all nonblocking and continuous assignments settle.
        if ({held_out, seen_out} !== {held, seen})
            $fatal(1, "t=%0t clk=%b%b rst=%b%b data=%b held/seen=%b%b expected=%b%b",
                   $time, clk_src, clk_dst, rst_src, rst_dst_n, data_in,
                   held_out, seen_out, held, seen);
    endtask

    task dst_cycle(input logic held, seen);
        clk_dst = 0; sample(held, seen);
        clk_dst = 1; sample(held, seen);
    endtask

    initial begin
        // Reset wins over data. The rising-edge source ignores a falling edge.
        #1; rst_dst_n = 0;
        #1; clk_src = 1; sample(0, 0);
        rst_src = 0; sample(0, 0);
        clk_src = 0; sample(0, 0);
        clk_src = 1; sample(1, 0);

        // Two falling edges release reset. Two more transfer the level.
        rst_dst_n = 1; sample(1, 0);
        repeat (3) dst_cycle(1, 0);
        dst_cycle(1, 1);

        // Coincident active edges: the receiver must sample the old 1.
        data_in = 0; sample(1, 1);
        clk_src = 0; sample(1, 1);
        {clk_src, clk_dst} = 2'b10; sample(0, 1);
        clk_dst = 1; sample(0, 1);
        dst_cycle(0, 1);
        dst_cycle(0, 0);

        // An entire source pulse between destination edges must be missed.
        data_in = 1; clk_src = 0; sample(0, 0);
        clk_src = 1; sample(1, 0);
        data_in = 0; clk_src = 0; sample(1, 0);
        clk_src = 1; sample(0, 0);
        repeat (3) dst_cycle(0, 0);

        // Offset edges and a stopped source.
        data_in = 1; sample(0, 0);
        clk_src = 0; sample(0, 0);
        clk_src = 1; sample(1, 0);
        dst_cycle(1, 0);
        dst_cycle(1, 1);

        // Destination reset asserts without a clock and affects only its domain.
        rst_dst_n = 0; sample(1, 0);
        dst_cycle(1, 0);
        rst_dst_n = 1; sample(1, 0);
        dst_cycle(1, 0);
        // Interrupt release. The two-edge release delay must restart.
        rst_dst_n = 0; sample(1, 0);
        rst_dst_n = 1; sample(1, 0);
        repeat (3) dst_cycle(1, 0);
        dst_cycle(1, 1);

        // Source reset is synchronous. Its new level crosses in two samples.
        rst_src = 1; sample(1, 1);
        clk_src = 0; sample(1, 1);
        dst_cycle(1, 1);
        clk_src = 1; sample(0, 1);
        dst_cycle(0, 1);
        dst_cycle(0, 0);
        $display("PASS");
        $finish;
    end
endmodule
"""


def verify(work, rtl):
    (work / "dut.sv").write_text(rtl)
    (work / "tb.sv").write_text(TB)
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", "dut.sv", "tb.sv")
    if "PASS" not in run(work, "vvp", "sim").splitlines():
        raise RuntimeError("LevelBridge simulation stopped before the last check")
    run(work, "yosys", "-q", "-p",
        "read_verilog -sv dut.sv; synth -top LevelBridge -noabc; check -assert")


if __name__ == "__main__":
    source = ROOT / "examples/clocks/level.xdl"
    with TemporaryDirectory() as tmp:
        verify(Path(tmp), compile_source(source.read_text()).rtl())
    print("LevelBridge: independent and simultaneous edges, missed pulse, reset and synthesis passed")
