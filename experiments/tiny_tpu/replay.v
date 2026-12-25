// Verilog-2001 stimulus and observation only. Capture settled post-edge pins.
module replay;
  reg clk, rst_n, start;
  reg [127:0] a, b;
  wire [511:0] c;
  wire done;
  integer inputs, outputs, count, t, fields;
  reg [31:0] prev;
  flat dut(.clk(clk), .rst_n(rst_n), .start(start), .a(a), .b(b), .done(done), .c(c));
  initial begin
    inputs = $fopen("stimulus.txt", "r");
    outputs = $fopen("trace.txt", "w");
    clk = 0;
    rst_n = 1;
    if (!$value$plusargs("count=%d", count)) $finish;
    for (t=0; t<count; t=t+1) begin
      #1;
      fields = $fscanf(inputs, "%b %b %h %h", rst_n, start, a, b);
      if (fields != 4) $finish;
      if ($test$plusargs("bad_sign")) a[7] = 0;
      #3;
      if (!rst_n) $fdisplay(outputs, "%d reset %b %h", t, done, c);
      prev = c[511:480];
      #1 clk = 1;
      #4;
      if ($test$plusargs("late_last"))
        $fdisplay(outputs, "%d edge %b %h", t, done, {prev, c[479:0]});
      else
        $fdisplay(outputs, "%d edge %b %h", t, done, c);
      #1 clk = 0;
    end
    $fclose(inputs);
    $fclose(outputs);
    $finish;
  end
endmodule
