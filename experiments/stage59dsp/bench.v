`timescale 1ns/1ps
module bench;
    parameter integer ROWS = 0;
    reg [49:0] stream [0:ROWS-1];
    reg clk = 0, rst, pulse;
    reg [7:0] a, b;
    wire [15:0] result;
    reg [15:0] prior, wanted;
    integer i, checks = 0;
`ifdef ROUTED
    top
`else
    Product
`endif
    dut(.clk(clk), .rst(rst), .a(a), .b(b), .result(result));

    task sample(input [55:0] phase, input [15:0] expected);
        begin
            if (result !== expected) begin
                $display("DIFF %0d %0s %04h %04h", i+1, phase, expected, result);
                $finish;
            end
            checks = checks + 1;
        end
    endtask

    initial begin
        $readmemh("../vectors.hex", stream);
        for (i = 0; i < ROWS; i = i+1) begin
            {pulse, rst, a, b, prior, wanted} = stream[i];
            #2;
            if (i != 0) sample("before", prior);
            clk = 1;
            #2;
            sample("after", wanted);
            if (pulse) begin
                rst = 1;
                #1;
                sample("assert", wanted);
            end
            clk = 0;
            #2;
            sample("falling", wanted);
            if (pulse) begin
                rst = 0;
                #1;
                sample("release", wanted);
            end
        end
        $display("PASS %0d %0d", ROWS, checks);
    end
endmodule
