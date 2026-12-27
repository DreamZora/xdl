`timescale 1ns/1ps
module tb;
    reg clk, rst, re, we;
    reg [ADDR_BITS-1:0] raddr, waddr;
    reg [15:0] wdata, mask;
    wire [15:0] q, delayed;
    Ram chip(.*);

    integer fd, step;
    initial begin
        fd = $fopen("stimulus.txt", "r");
        if (!fd) $fatal(1, "no input");
        #2 clk = 0;
        for (step = 1; !$feof(fd); step = step+1) begin
            if ($fscanf(fd, "%h %h %h %h %h %h %h\n", rst, re, raddr, we, waddr, wdata, mask) != 7)
                $fatal(1, "invalid stimulus");
            #10;
            if (step > 1) $display("%0d P %b %b", step, q, delayed);
            #10 clk = 1;
            #10 $display("%0d S %b %b", step, q, delayed);
            #10 clk = 0;
        end
        $display("END %0d", step-1);
        $fclose(fd);
    end
endmodule
