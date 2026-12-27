module tb #(parameter W = 16, A = 8);
    reg clk = 0;
    reg rst, re, we;
    reg [A-1:0] raddr, waddr;
    reg [W-1:0] wdata, mask, expected, previous;
    wire [W-1:0] q;
    Ram dut(clk, rst, re, raddr, we, waddr, wdata, mask, q);
    integer fd, n = 0;
    initial begin
        fd = $fopen("stim.txt", "r");
        if (!fd) $fatal(1, "missing stimulus");
        while ($fscanf(fd, "%h %h %h %h %h %h %h %h", rst, re, raddr, we, waddr,
                       wdata, mask, expected) == 8) begin
            #1;
            if (n && q !== previous) $fatal(1, "before %0d %h %h", n+1, previous, q);
            clk = 1;
            #1;
            if (q !== expected) $fatal(1, "after %0d %h %h", n+1, expected, q);
            previous = expected;
            clk = 0;
            #1;
            n = n + 1;
        end
        $fclose(fd);
        $display("checked %0d", n);
    end
endmodule
