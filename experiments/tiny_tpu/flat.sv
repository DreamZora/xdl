// Native array ports on one side, row-major V-2001 vectors on the other.
module flat(input logic clk, rst_n, start, input logic [127:0] a, b,
            output wire done, output wire [511:0] c);
  wire signed [7:0] aa[4][4], bb[4][4];
  wire signed [31:0] cc[4][4];
  for (genvar i=0; i<4; i++) begin : rows
    for (genvar j=0; j<4; j++) begin : cols
      assign aa[i][j] = a[(4*i+j)*8 +: 8];
      assign bb[i][j] = b[(4*i+j)*8 +: 8];
      assign c[(4*i+j)*32 +: 32] = cc[i][j];
    end
  end
  tiny_tpu_top #(.N(4), .DATA_W(8), .ACC_W(32)) dut(
      .clk(clk), .rst_n(rst_n), .start(start), .done(done),
      .a_in(aa), .b_in(bb), .c_buf(cc),
      .dbg_fsm_state(), .dbg_weight(), .dbg_act(), .dbg_psum(), .dbg_west(), .dbg_south());
endmodule
