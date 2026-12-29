`timescale 1ns/1ns
module tb;
    reg clk, rst, valid_a, valid_b;
    wire mark_a, mark_b;
    reg [2:0] patterns [1:`SAMPLES];
    integer i;
    Capture dut(clk, rst, valid_a, valid_b, mark_a, mark_b);
    initial begin
        $dumpfile("wave.vcd");
        $dumpvars(0, dut);
        $readmemb("inputs.mem", patterns);
        clk = 0;
        for (i = 1; i <= `SAMPLES; i = i+1) begin
            {rst, valid_a, valid_b} = patterns[i];
            #2 clk = 1;
            #2 clk = 0;
            #1;
        end
    end
endmodule
