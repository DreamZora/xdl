module tb;
  localparam W = 2;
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
    tick(1, 0, 2, 1, 0);
    tick(0, 1, 0, 3, 5);
    tick(0, 0, 2, 0, 5);
    for (int a = 0; a < 4; a++)
      for (int b = 0; b < 4; b++)
        tick(0, 1, a, b, (a - b + 8) % 8);
    tick(0, 1, 3, 0, 3);
    tick(1, 1, 0, 1, 0);
    tick(0, 0, 3, 2, 0);
    tick(0, 1, 1, 2, 7);
    $display("PASS");
    $finish;
  end
endmodule
