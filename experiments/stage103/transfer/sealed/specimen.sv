// Oracle cross-check only. No contender uses this as a source or as the expected trace.
module Trial(
  input clk, rst, home, en,
  input [1:0] ab,
  output reg [3:0] pos_q,
  output reg tick, fault
);
  reg [1:0] prev;
  wire moved = ^(prev ^ ab);
  wire diagonal = &(prev ^ ab);
  wire forward = prev[1] ^ ab[0];
  always @(posedge clk) begin
    tick <= 0;
    fault <= 0;
    if (rst) begin
      prev <= 0;
      pos_q <= 0;
    end else if (home) begin
      prev <= ab;
      pos_q <= 0;
    end else if (en) begin
      prev <= ab;
      fault <= diagonal;
      if (moved) begin
        tick <= 1;
        pos_q <= forward ? pos_q + 1 : pos_q - 1;
      end
    end
  end
endmodule
