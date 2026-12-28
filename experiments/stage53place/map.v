(* techmap_celltype = "$mul" *)
module booth8 (A,B,Y);
  parameter A_WIDTH=8, B_WIDTH=8, Y_WIDTH=16, A_SIGNED=0, B_SIGNED=0;
  input [A_WIDTH-1:0] A;
  input [B_WIDTH-1:0] B;
  output [Y_WIDTH-1:0] Y;
  wire _TECHMAP_FAIL_ = A_WIDTH!=8 || B_WIDTH!=8 || Y_WIDTH!=16 || A_SIGNED!=B_SIGNED;
  wire [8:0] x = {A_SIGNED && A[7],A};
  wire [8:0] y = {B,1'b0};
  wire [35:0] pp;
  wire [3:0] neg, ext;
  genvar i;
  generate for (i=0;i<4;i=i+1) begin:digit
    wire single = y[2*i] ^ y[2*i+1];
    wire twice = !single && (y[2*i+1] ^ y[2*i+2]);
    wire [8:0] signmask = {9{y[2*i+2]}};
    assign neg[i] = y[2*i+2];
    assign pp[9*i +: 9] = single ? (x ^ signmask) : (({A,1'b0} & {9{twice}}) ^ signmask);
    assign ext[i] = A_SIGNED ? pp[9*i+8] : neg[i];
  end endgenerate
  wire [15:0] r0 = {4'h5,!ext[0],{2{ext[0]}},pp[0 +: 9]};
  wire [15:0] r1 = {4'b0,!ext[1],pp[9 +: 9],1'b0,neg[0]};
  wire [15:0] r2 = {2'b0,!ext[2],pp[18 +: 9],1'b0,neg[1],2'b0};
  wire [15:0] r3 = {!ext[3],pp[27 +: 9],1'b0,neg[2],4'b0};
  wire [15:0] r4 = {(!A_SIGNED && neg[3]) ? A : 8'd0,1'b0,neg[3],6'b0};
`ifdef SIGNED_TREE
  wire [15:0] u0 = r0 ^ r3 ^ r4;
  wire [15:0] v0 = ((r0 & r3) | ((r0 ^ r3) & r4)) << 1;
  wire [15:0] u1 = v0 ^ r1 ^ r2;
  wire [15:0] v1 = ((v0 & r1) | ((v0 ^ r1) & r2)) << 1;
  wire [15:0] u2 = u0 ^ u1 ^ v1;
  wire [15:0] v2 = ((u0 & u1) | ((u0 ^ u1) & v1)) << 1;
  assign Y = u2 + v2;
`else
  wire [15:0] u0 = r0 ^ r1 ^ r3;
  wire [15:0] v0 = ((r0 & r1) | ((r0 ^ r1) & r3)) << 1;
  wire [15:0] u1 = u0 ^ r2 ^ r4;
  wire [15:0] v1 = ((u0 & r2) | ((u0 ^ r2) & r4)) << 1;
  assign Y = v0 + u1 + v1;
`endif
endmodule

// Experimental, exact-width combinational Yosys map. Each radix-4 digit
// contributes one of 0, A, 2A, -A and -2A. Negative digits use a one's
// complement row plus a correction bit in the next row. In unsigned mode
// the fifth row also restores the weight of the top input bit.
// SIGNED_TREE selects the compressor grouping, not signedness. The cell's
// A_SIGNED and B_SIGNED parameters continue to select arithmetic semantics.
