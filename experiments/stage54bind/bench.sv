`timescale 1ns/1ps
module Test;
    reg clk = 0, rst, en_l, en_r, d_l, d_r;
    reg [7:0] a, b;
    wire q_l, q_r, grant;
    wire [15:0] product;
    `XUMI_BIND_DUT dut(.*);
    reg [20:0] vectors [0:47];
    integer i;
    task automatic sample(input phase);
        $display("%0d %b %b %b %b %d", i, phase, q_l, q_r, grant, product);
    endtask
    initial begin
        $readmemh("vectors.hex", vectors);
        for (i = 0; i < 48; i = i + 1) begin
            {rst, en_l, en_r, d_l, d_r, a, b} = vectors[i];
            #5;
            if (i != 0) sample(0);
            #5 clk = 1;
            #5 sample(1);
            #5 clk = 0;
        end
    end
endmodule
