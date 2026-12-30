`timescale 1ns/1ps
// Use a separate byte table, integer multiplication and three samples of
// the old launch level. The reference never reads the supplied RAM image.
module bench;
  reg clk, probe, rst, clear, step_in, we;
  reg [7:0] data;
  wire [15:0] product;
  wire seen;
  integer i, j, row, samples, writes;
  reg [15:0] words [0:255];
  reg [15:0] pair, expected;
  reg ready;
  reg [2:0] history;
  reg observe;
  lookup dut(.clk(clk), .probe(probe), .rst(rst), .clear(clear),
             .step_in(step_in), .we(we), .data(data), .product(product), .seen(seen));
  task check_output;
    begin
      if (product !== expected || seen !== history[2])
        $fatal(1, "cycle=%0d expected=%h/%b got=%h/%b", i, expected, history[2], product, seen);
      samples=samples+1;
    end
  endtask
  initial begin
    for (j=0; j<256; j=j+1) words[j] = (16'h9e37*j + 16'h5a91);
    samples=0; writes=0;
    clk=0; probe=0;
    for (i=0; i<800; i=i+1) begin
      rst=(i==0 || i==502); clear=(i==0 || i==480);
      step_in=(i%19 != 3);
      we=i>=281 && i<529 && (i%24)<12;
      data=(13*i+42);
      observe=(i%2)==0 && (i<300 || i>=320);
      #2;
      if (i!=0) check_output;
      if (observe) history = clear ? 3'b0 : {history[1:0],ready};
      if (rst) begin
        ready=0; row=0; expected=0; pair=0;
      end else begin
        ready=we;
        expected=pair[15:8]*pair[7:0];
        if (step_in) pair=words[row];
        if (we) begin
          words[row]=row*256+data; writes=writes+1;
        end
        if (step_in) row=(row+1)%256;
      end
      {clk,probe}={1'b1,observe}; #3; check_output;
      {clk,probe}=2'b00; #2; check_output;
    end
    $display("PASS samples=%0d writes=%0d",samples,writes);
    $finish;
  end
endmodule
