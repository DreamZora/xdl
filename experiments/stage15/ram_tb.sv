// A masked update to the selected word must leave the old data on q this edge.
module tb;
    reg clk, re, raddr, we, waddr;
    reg [1:0] wdata, mask;
    wire [1:0] q;
    Ram dut(.*);
    task cycle(input addr, read_enable, write_enable, input [1:0] data, bits, expected);
        begin
            raddr = addr;
            waddr = addr;
            re = read_enable;
            we = write_enable;
            wdata = data;
            mask = bits;
            #5 clk = 1;
            #1 if (q !== expected) $fatal(1, "at %0t expected %b got %b", $time, expected, q);
            #4 clk = 0;
        end
    endtask
    initial begin
        clk = 0;
        cycle(0, 0, 1, 1, 3, 2'bxx);
        cycle(1, 1, 1, 2, 3, 2'bxx);
        cycle(0, 1, 1, 2, 2, 1);
        cycle(0, 1, 0, 0, 0, 3);
        cycle(1, 1, 0, 0, 0, 2);
        cycle(0, 0, 0, 0, 0, 2);
        $display("checked six reads");
    end
endmodule
