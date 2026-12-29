module smoke;
  reg clk, rst, home, en;
  reg [1:0] ab;
  wire [3:0] pos_q;
  wire tick, fault;
  Trial dut(.*);
  task step(input [4:0] controls, input [5:0] expected);
    begin
      {rst, home, en, ab} = controls;
      #2; clk = 1; #2;
      if ({pos_q, tick, fault} !== expected)
        $fatal(1, "input=%b expected=%b actual=%b",controls,expected,{pos_q,tick,fault});
      clk = 0; #1;
    end
  endtask
  initial begin
    clk = 0;
    step(5'b10000,6'b000000);
    step(5'b00101,6'b000110);
    step(5'b00111,6'b001010);
    step(5'b00101,6'b000110);
    step(5'b00110,6'b000101);
    step(5'b00001,6'b000100);
    $display("smoke OK");
    $finish;
  end
endmodule
