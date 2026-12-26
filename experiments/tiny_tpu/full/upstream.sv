// Drive the original 4x4 top. The adapter only packs and unpacks its pins.
module replay;
  logic clk, rst_n, start, next_clk, next_reset;
  logic [127:0] a, b;
  wire signed [7:0] a_in[4][4], b_in[4][4], dbg_weight[4][4], dbg_act[4][4], dbg_west[4];
  wire signed [31:0] c_buf[4][4], dbg_psum[4][4], dbg_south[4];
  wire done;
  wire [2:0] dbg_fsm_state;
  wire [127:0] echo_a, echo_b, weight, act, south;
  wire [511:0] result, psum;
  wire [31:0] west;
  tiny_tpu_top #(.N(4), .DATA_W(8), .ACC_W(32)) dut(.*);

  for (genvar i = 0; i < 4; i++) begin : rows
    assign west[i*8 +: 8] = dbg_west[i];
    assign south[i*32 +: 32] = dbg_south[i];
    for (genvar j = 0; j < 4; j++) begin : cols
      localparam int LANE = 4*i+j;
      assign a_in[i][j] = a[LANE*8 +: 8];
      assign b_in[i][j] = b[LANE*8 +: 8];
      assign echo_a[LANE*8 +: 8] = dut.a_in[i][j];
      assign echo_b[LANE*8 +: 8] = dut.b_in[i][j];
      assign result[LANE*32 +: 32] = c_buf[i][j];
      assign weight[LANE*8 +: 8] = dbg_weight[i][j];
      assign act[LANE*8 +: 8] = dbg_act[i][j];
      assign psum[LANE*32 +: 32] = dbg_psum[i][j];
    end
  end

  integer src, dest, count;
  initial begin
    clk = 0;
    rst_n = 1;
    src = $fopen("stimulus.txt", "r");
    dest = $fopen("trace.txt", "w");
    if (src == 0 || dest == 0 || !$value$plusargs("count=%d", count))
      $fatal(1, "missing file or event count");
    for (int i = 1; i <= count; i++) begin
      #1;
      if ($fscanf(src, "%h %h %h %h %h", next_clk, next_reset, start, a, b) != 5)
        $fatal(1, "bad input at event %0d", i);
      #1; {clk, rst_n} = {next_clk, next_reset};
      #1;
      $fdisplay(dest, "%0d %h %h %h %h %h %h %h %h %h %h %h %h %h",
                i, dut.clk, dut.rst_n, dut.start, echo_a, echo_b, result, done,
                dbg_fsm_state, weight, act, psum, west, south);
    end
    $fdisplay(dest, "DONE");
    $fclose(src);
    $fclose(dest);
    $finish;
  end
endmodule
