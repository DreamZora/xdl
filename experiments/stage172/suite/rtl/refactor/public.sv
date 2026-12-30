module tb;
  localparam W = 8;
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
    tick(1, 1,  90,  46,   0);
    tick(0, 0,   1, 255,   0);
    tick(0, 1,  14,  55,  41);
    tick(0, 1, 250,   2, 264);
    tick(0, 0,  90,  12, 264);
    tick(0, 1,   0, 255, 255);
    tick(0, 1, 229, 229,   0);
    tick(0, 1,   1,   0, 511);
    tick(1, 1,   3,   5,   0);
    tick(0, 1,   0,   1,   1);
    $display("PASS");
    $finish;
  end
endmodule
