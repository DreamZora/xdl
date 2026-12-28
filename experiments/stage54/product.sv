`timescale 1ns/1ps
module Sweep;
    reg clk = 0, rst = 1, en_l = 0, en_r = 0, d_l = 0, d_r = 0;
    reg [7:0] a, b;
    wire q_l, q_r, grant;
    wire [15:0] product;
    Bank dut(.*);
    integer n;
    initial begin
        // A real rising reset edge, then a stopped clock throughout the product sweep.
        #1 clk = 1;
        #1 clk = 0;
        #1 rst = 0;
        for (n = 0; n < 65536; n = n + 1) begin
            {a, b} = n[15:0];
            #1;
            if ({q_l, q_r, grant} !== 3'b000) $fatal(1, "state changed at %d", n);
            $display("%04x", product);
        end
    end
endmodule
