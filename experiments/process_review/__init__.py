"""Reproducers for EDA tool status and cleanup, independent of Xumi."""

GOOD = """module tb;
  initial begin
    $display("PASS");
    $finish(0);
  end
endmodule
"""

ERROR = GOOD.replace('$display("PASS");', '$error("probe"); $display("PASS");')
