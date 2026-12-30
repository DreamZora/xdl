module tb;
  localparam W = 65;
  reg clk = 0, rst, capture;
  reg [W-1:0] start_tick, end_tick;
  wire [W:0] stamp;
  Trial dut(.*);

  integer cycle = 0;
  reg [W:0] previous;
  task automatic tick(input bit clear, take, input [W-1:0] a, b, input [W:0] expected);
    rst = clear;
    capture = take;
    start_tick = a;
    end_tick = b;
    #1;
    if (cycle && stamp !== previous)
      $fatal(1, "cycle %0d before edge: expected %h got %h", cycle, previous, stamp);
    clk = 1; #1;
    if (stamp !== expected)
      $fatal(1, "cycle %0d after edge: expected %h got %h", cycle, expected, stamp);
    previous = expected;
    clk = 0; #1;
    cycle = cycle + 1;
  endtask

  initial begin
    localparam [64:0] MSB = 65'h1_0000_0000_0000_0000;
    localparam [64:0] MAX = 65'h1_ffff_ffff_ffff_ffff;
    tick(1, 1,   0,      MAX,      0);
    tick(0, 1,   0,      MSB,      {1'b0, MSB});
    tick(0, 1,   MSB,    0,        {1'b1, MSB});
    tick(0, 0,   1,      MSB,      {1'b1, MSB});
    tick(0, 1,   MAX,    4,        {1'b1, 65'd5});
    tick(0, 1,   MSB-1,  MSB+1,    2);
    tick(0, 1,   MSB+1,  MSB,      {1'b1, MAX});
    tick(0, 1,   MAX,    MAX,      0);
    tick(0, 1,   0,      MAX,      {1'b0, MAX});
    tick(1, 0,   MSB,    MAX,      0);
    tick(0, 1,   MSB,    MSB-1,    {1'b1, MAX});
    $display("PASS");
    $finish;
  end
endmodule
