`timescale 1ns/1ps
module tb;
    reg clk = 0, d = 0;
    reg bits [0:2];
    wire q;
    integer i;
    output_register dut(.clk(clk), .d(d), .q(q));
    initial begin
        $readmemb("stimulus.txt", bits);
        #1 $display("cold %b", q);
        for (i = 0; i < 3; i = i + 1) begin
            d = bits[i];
            #4 clk = 1;
            #1 $display("edge %0d %b", i + 1, q);
            #5 clk = 0;
        end
    end
endmodule
