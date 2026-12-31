"""Check definition sharing and state isolation with Icarus and Yosys."""

from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .check import run_tb
from .project import Project
from .verify_rtl import ROOT, run, target_arg, write_dut, yosys_read


WIDTHS = (8, 16) * 32
EXPECTED = {"Counter$W$8": 32, "Counter$W$16": 32}


def bank():
    ports, instances, drives = [], [], []
    for i, width in enumerate(WIDTHS):
        ports.append(f"out q{i}: uint[{width}]")
        instances.append(
            f"        inst c{i} = Counter[W = {width}]"
            f"(clk = clk, rst = rst, clear = 0, enable = bit_at(en, {i}))"
        )
        drives.append(f"        drive q{i} = c{i}.value")
    return "\n".join([
        "module Bank(in clk: clock, in rst: bit, in en: uint[64],",
        "    " + ",\n    ".join(ports) + ") {",
        "    sync rising(clk) reset high(rst) {",
        *instances, *drives, "    }", "}", "",
    ])


def testbench():
    # Widen the observed ports only in the bench. The oracle uses an integer
    # per lane and checks the old and new values around every sampled edge.
    ports = "\n".join(
        f"    wire [{width-1}:0] q{i}; assign observed[{i}] = q{i};"
        for i, width in enumerate(WIDTHS)
    )
    return """
module tb;
    logic clk = 0, rst;
    logic [63:0] en;
    wire [15:0] observed [0:63];
    integer expected [0:63];
    integer cycle = 0, lane;
""" + ports + """
    Bank dut(.*);

    task compare_all;
        integer i;
        for (i = 0; i < 64; i = i + 1)
            if (observed[i] !== expected[i])
                $fatal(1, "cycle %0d clk=%b c%0d: got %h expected %h rst=%b en=%h",
                       cycle, clk, i, observed[i], expected[i], rst, en);
    endtask

    task tick(input logic reset, input logic [63:0] mask);
        integer i;
        rst = reset; en = mask; #1;
        if (cycle != 0) compare_all();
        clk = 1; #1;
        cycle = cycle + 1;
        for (i = 0; i < 64; i = i + 1)
            if (reset) expected[i] = 0;
            else if (mask[i]) expected[i] = (expected[i] + 1) % (i % 2 ? 65536 : 256);
        compare_all();
        clk = 0; #1;
    endtask

    initial begin
        tick(1, '1);
        repeat (5) tick(0, 64'b1 << 16);
        for (lane = 0; lane < 64; lane = lane + 1)
            tick(0, 64'b1 << lane);
        // Narrow lanes wrap while wide lanes pass 255 without wrapping.
        repeat (260) begin
            tick(0, 64'h5555555555555555);
            tick(0, 64'haaaaaaaaaaaaaaaa);
        end
        tick(0, '0);
        tick(1, '1);
        tick(0, '0);
        // Run just one wide lane to the 16-bit boundary, then check all 64.
        en = 64'b1 << 17;
        repeat (65535) begin
            #1; clk = 1; #1; clk = 0;
        end
        cycle = cycle + 65535;
        expected[17] = 65535;
        tick(0, 64'b1 << 17);
        tick(0, 64'b1 << 17);
        tick(1, '0);
        $display("PASS");
        $finish;
    end
endmodule
"""


def verify(work, rtl, target="sv"):
    write_dut(work, rtl, target)
    (work / "tb.sv").write_text(testbench())
    run_tb(work, target)
    run(work, "yosys", "-q", "-p",
        f"{yosys_read(target)}; hierarchy -check -top Bank; proc; check -assert; "
        "write_json bank.json; synth -top Bank -noabc; check -assert")
    modules = json.loads((work / "bank.json").read_text())["modules"]
    if set(modules) != {"Bank", *EXPECTED}:
        raise AssertionError(f"unexpected reachable modules: {sorted(modules)}")
    cells = modules["Bank"]["cells"].values()
    counts = Counter(cell["type"] for cell in cells if cell["type"] in modules)
    if counts != EXPECTED:
        raise AssertionError(f"expected {EXPECTED}, got {counts}")


def check_pair(work, target="sv"):
    """Replay the same stimuli after edits without reusing simulator state."""
    files = {name: (ROOT / "examples" / name).read_text() for name in (
        "hierarchy/Pair.xum", "hierarchy/Lane.xum", "counter/next.xum"
    )}
    project = Project()
    for width, stride in ((4, 1), (8, 1), (8, 2), (4, 1)):
        snapshot = files.copy()
        snapshot["counter/next.xum"] = files["counter/next.xum"].replace(
            "count +% 1", f"count +% {stride}")
        build = project.build(snapshot, "Pair", {"W": width})
        rtl = build.rtl(target=target)
        if rtl != Project().build(snapshot, "Pair", {"W": width}).rtl(target=target):
            raise AssertionError("incremental RTL differs from clean build")
        write_dut(work, rtl, target)
        (work / "tb.sv").write_text(f"""
module tb;
    logic clk = 0, rst, en_a, en_b;
    wire [{width-1}:0] a;
    wire [{2*width-1}:0] b;
    integer x = 0, y = 0, i;
    Pair dut(.*);
    initial begin
        for (i = 0; i < 530; i = i + 1) begin
            rst = (i == 0 || i == 526);
            en_a = i % 3 != 0;
            en_b = i % 2 == 0;
            #1; clk = 1; #1;
            if (rst) begin x = 0; y = 0; end
            else begin
                if (en_a) x = (x + {stride}) % {1 << width};
                if (en_b) y = (y + {stride}) % {1 << (width * 2)};
            end
            if (a !== x || b !== y)
                $fatal(1, "sample %d: got %d/%d expected %d/%d", i, a, b, x, y);
            clk = 0;
        end
        $display("PASS");
        $finish;
    end
endmodule
""")
        run_tb(work, target)
        run(work, "yosys", "-q", "-p",
            f"{yosys_read(target)}; hierarchy -check -top Pair; synth -top Pair -noabc; check -assert")


def main(target="sv"):
    counter = (ROOT / "examples/counter/next.xum").read_text()
    build = Project().build({"bank.xum": bank(), "counter.xum": counter}, "Bank")
    if set(build.definitions) != {"Bank", *EXPECTED}:
        raise AssertionError(f"unexpected specializations: {sorted(build.definitions)}")
    with TemporaryDirectory() as tmp:
        verify(Path(tmp), build.rtl(target=target), target)
        check_pair(Path(tmp), target)
    print("Pair: 4 snapshots, 2120 samples and synthesis passed")
    print("Bank: 2 counter definitions, 64 independent instances, both wraps and synthesis passed")


if __name__ == "__main__":
    main(target_arg(__doc__))
