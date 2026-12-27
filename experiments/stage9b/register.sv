`timescale 1ns/1ps
module RegisterTest;
    reg clk = 0, rst, enable, data;
    wire q;
    SampleTop dut(.clk(clk), .rst(rst), .enable(enable), .data(data), .q(q));
    task automatic tick(input r, e, d);
        rst = r; enable = e; data = d;
        #1 clk = 1; #1 clk = 0; #1;
    endtask
    integer i;
    initial begin
        for (i = 0; i < 16; i = i + 1) begin
            tick(1, 1, 0);
            tick(0, 1, i[3]);
            if (q !== i[3]) $fatal(1, "seed failure %0d", i);
            tick(i[2], i[1], i[0]);
            $display("CASE %0d %b", i, q);
        end
    end
endmodule
