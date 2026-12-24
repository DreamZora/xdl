"""Check masked 1R1W RAM against a four-state word model and inspect synthesis."""

import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from .check import synthesize
from .frontend import compile_source
from .verify_rtl import ROOT, run


POLICIES = ("read_old", "read_new", "read_now")


def select_mode(source, mode):
    pattern = "read_old(cells, raddr, re)"
    if source.count(pattern) != 1 or mode not in POLICIES:
        raise AssertionError(f"cannot select RAM mode {mode}")
    return source.replace(pattern, "read_now(cells, raddr)" if mode == "read_now"
                          else pattern.replace("read_old", mode))


def stimuli(width, depth):
    full = (1 << width) - 1
    even = sum(1 << i for i in range(0, width, 2))
    last = depth - 1
    capacity = 1 << max(1, last.bit_length())
    # rst, re, raddr, we, waddr, wdata, mask
    yield 1, 1, 0, 1, 0, full, full
    yield 0, 1, 0, 0, 0, 0, 0       # untouched word must still be X
    yield 0, 1, 0, 1, 0, full, even  # partially known collision
    yield 0, 1, 0, 0, 0, 0, 0
    for i in range(depth):
        yield 0, 0, 0, 1, i, (i + 1) & full, full
    yield 0, 1, last, 1, last, full, full
    yield 0, 1, last, 1, last, 0, even
    yield 0, 1, last, 1, last, full, 0
    yield 0, 0, 0, 1, last, full, full
    yield 0, 1, last, 0, last, 0, full
    yield 1, 1, last, 1, last, 0, full  # reset wins, preserving the array
    yield 0, 1, last, 0, 0, 0, 0
    for i in range(depth, capacity):
        yield 0, 1, i, 1, i, full, full
    for i in range(depth):
        yield 0, 1, i, 0, 0, 0, 0
    rng = Random(314)
    for i in range(96):
        r = rng.randrange(capacity)
        w = r if i % 3 == 0 else rng.randrange(capacity)
        yield (int(i == 57), rng.randrange(2), r, rng.randrange(2),
               w, rng.getrandbits(width), rng.getrandbits(width))


def testbench(width, depth, mode):
    address = max(1, (depth - 1).bit_length())
    zero = "0" * width
    words = ["x" * width] * depth
    expected = zero
    calls = []
    for rst, re, r, we, w, data, mask in stimuli(width, depth):
        old = words[r] if r < depth else zero
        before = old if mode == "read_now" else expected
        if rst:
            expected = zero
        else:
            if we and w < depth:
                # Update individual bits to preserve unwritten Xs.
                words[w] = "".join(
                    str(data >> i & 1) if mask >> i & 1 else words[w][-i - 1]
                    for i in reversed(range(width))
                )
            if re:
                expected = words[r] if mode == "read_new" and r < depth else old
        if mode == "read_now":
            expected = words[r] if r < depth else zero
        calls.append(f"        tick({rst}, {re}, {r}, {we}, {w}, {data}, {mask}, "
                     f"{width}'b{before}, {width}'b{expected});")
    return f"""
module tb;
    logic clk = 0, rst, re, we;
    logic [{address-1}:0] raddr, waddr;
    logic [{width-1}:0] wdata, mask;
    wire [{width-1}:0] q;
    integer sample = 0;
    Ram dut(.*);
    task tick(input logic reset, ren, input logic [{address-1}:0] ra,
              input logic wen, input logic [{address-1}:0] wa,
              input logic [{width-1}:0] data, enables, previous, expected);
        rst = reset; re = ren; raddr = ra; we = wen;
        waddr = wa; wdata = data; mask = enables;
        #1;
        if ((sample || {int(mode == "read_now")}) && q !== previous)
            $fatal(1, "before sample %0d q=%b expected=%b", sample + 1, q, previous);
        sample = sample + 1;
        clk = 1; #1;
        if (q !== expected)
            $fatal(1, "sample %0d q=%b expected=%b rst=%b re=%b ra=%d we=%b wa=%d data=%b mask=%b",
                   sample, q, expected, rst, re, raddr, we, waddr, wdata, mask);
        clk = 0; #1;
    endtask
    initial begin
""" + "\n".join(calls) + """
        $display("PASS");
        $finish;
    end
endmodule
""", len(calls)


def clear_array(width, depth):
    """Structural comparison only. Array reset changes the observable semantics."""
    address = max(1, (depth - 1).bit_length())
    return f"""
module Ram(input clk, rst, re, we, input [{address-1}:0] raddr, waddr,
           input [{width-1}:0] wdata, mask, output reg [{width-1}:0] q);
    reg [{width-1}:0] words [0:{depth-1}];
    integer i;
    always @(posedge clk) begin
        if (rst) begin
            q <= 0;
            for (i = 0; i < {depth}; i = i + 1) words[i] <= 0;
        end else begin
            if (re) q <= raddr < {depth} ? words[raddr] : 0;
            if (we && waddr < {depth})
                for (i = 0; i < {width}; i = i + 1)
                    if (mask[i]) words[waddr][i] <= wdata[i];
        end
    end
endmodule
"""


def structure(work, width, depth, policy):
    run(work, "yosys", "-q", "-p",
        "read_verilog -sv dut.sv; hierarchy -check -top Ram; proc; opt; memory_dff; "
        "memory_share; memory_collect; opt_clean; check -assert; write_json ram.json")
    cells = json.loads((work / "ram.json").read_text())["modules"]["Ram"]["cells"].values()
    memories = [c["parameters"] for c in cells if c["type"] == "$mem_v2"]
    shapes = [tuple(int(p[k], 2) for k in ("SIZE", "WIDTH", "RD_PORTS", "WR_PORTS")) for p in memories]
    if policy != "clear_array" and shapes != [(depth, width, 1, 1)]:
        raise AssertionError(f"{policy} expected one {depth}x{width} 1R1W memory, got {shapes}")
    total, dffs = synthesize(work, "Ram")
    print(f"Ram {policy} W={width} D={depth}: (depth,width,reads,writes)={shapes}, "
          f"{total} generic cells, {dffs} DFFs")


def verify(work, source):
    configs = samples = 0
    for depth in (1, 3, 5, 8, 9):
        for width in (1, 8, 17):
            for policy in POLICIES:
                variant = select_mode(source, policy)
                design = compile_source(variant, {"D": depth, "W": width})
                bench, count = testbench(width, depth, policy)
                (work / "dut.sv").write_text(design.rtl())
                (work / "tb.sv").write_text(bench)
                try:
                    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", "dut.sv", "tb.sv")
                    if "PASS" not in run(work, "vvp", "sim").splitlines():
                        raise RuntimeError("incomplete simulation")
                except RuntimeError as exc:
                    raise RuntimeError(f"Ram {policy} W={width} D={depth}: {exc}") from exc
                configs += 1
                samples += count
                if width == 8 and depth in (5, 8):
                    structure(work, width, depth, policy)
        if depth in (5, 8):
            (work / "dut.sv").write_text(clear_array(8, depth))
            structure(work, 8, depth, "clear_array")
    print(f"Ram: {configs} configurations, {samples} samples and synthesis checks passed")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        verify(Path(tmp), (ROOT / "examples/storage/ram.xdl").read_text())
