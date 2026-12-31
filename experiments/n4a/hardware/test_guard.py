"""Four-state conformance of the optional idle-block skip."""
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from ...syntax.verify_rtl import run
from .pack import guarded

BITS = """module XumiDffe2_x(C, D, E, Q);
  input C;
  input [1:0] D, E;
  output reg [1:0] Q;
  always @(posedge C)
    if (E[0]) Q[0] <= D[0];
  always @(posedge C)
    if (E[1]) Q[1] <= D[1];
endmodule
"""

BENCH = """module tb;
  reg c;
  reg [1:0] d, e, expect_q;
  wire [1:0] original_q, grouped_q;
  integer i;
  Original original(c, d, e, original_q);
  XumiDffe2_x grouped(c, d, e, grouped_q);
  function bit4;
    input [1:0] value;
    case (value)
      0: bit4 = 1'b0;
      1: bit4 = 1'b1;
      2: bit4 = 1'bx;
      3: bit4 = 1'bz;
    endcase
  endfunction
  initial begin
    c = 0;
    for (i = 0; i < 4096; i = i+1) begin
      d = {bit4(i[11:10]), bit4(i[9:8])}; e = 3;
      expect_q = d;
      #1; c = 1; #1; c = 0;
      d = {bit4(i[7:6]), bit4(i[5:4])};
      e = {bit4(i[3:2]), bit4(i[1:0])};
      if (e[0] === 1'b1) expect_q[0] = d[0];
      if (e[1] === 1'b1) expect_q[1] = d[1];
      #1; c = 1; #1; c = 0;
      if (original_q !== expect_q || grouped_q !== expect_q) begin
        $display("FAIL %0d", i);
        $finish(0);
      end
    end
    $display("PASS %0d", i);
    $finish(0);
  end
endmodule
"""


@unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "requires Icarus")
class IdleGuard(unittest.TestCase):
    def test_every_input_state_and_enable(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path/"dut.v").write_text(BITS.replace("XumiDffe2_x", "Original")+guarded(BITS))
            (path/"tb.v").write_text(BENCH)
            run(path, "iverilog", "-g2001", "-tnull", "dut.v")
            run(path, "iverilog", "-g2001", "-s", "tb", "-o", "sim", "dut.v", "tb.v")
            self.assertEqual(run(path, "vvp", "sim").strip(), "PASS 4096")
