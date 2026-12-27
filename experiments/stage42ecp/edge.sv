`timescale 1ns/1ps
module tb;
    reg clk = 0, rst, re, we;
    reg [ADDR_BITS-1:0] raddr, waddr;
    reg [15:0] wdata, mask, injected, touched;
    wire [15:0] q, delayed;
    Ram chip(.*);

    // WIRES

    integer fd, step, lane;
    initial begin
        // FORCE
        injected = 0;
        fd = $fopen("stimulus.txt", "r");
        if (!fd) $fatal(1, "no stimulus");
        for (step = 1; !$feof(fd); step = step+1) begin
            if ($fscanf(fd, "%h %h %h %h %h %h %h\n", rst, re, raddr, we, waddr, wdata, mask) != 7)
                $fatal(1, "invalid stimulus");
            #10 clk = 1;
            #10 $display("W %0d %04h %04h %03h %03h", step, enables, data_pins, write_row, read_row);
            #10 clk = 0;
        end
        $fclose(fd);

        // No storage model. Perturb only the physical outputs of blocks with
        // pending writes. Observe q before the next active edge captures it.
        fd = $fopen("masks.txt", "r");
        if (!fd) $fatal(1, "no masks");
        waddr = 13; raddr = 13; wdata = 16'h1231; rst = 0;
        while (!$feof(fd)) begin
            if ($fscanf(fd, "%h %h\n", mask, touched) != 2)
                $fatal(1, "invalid mask");
            re = 1; we = 1; injected = 0;
            #10 clk = 1;
            #10 $write("M %04h %04h %04h", mask, enables, q);
            injected = touched;
            #2 $write(" %04h", q);
            injected = 0;
            #10 clk = 0;
            we = 0;
            #10 clk = 1;
            #10 $write(" %04h %04h", q, delayed);
            injected = touched;
            #2 $write(" %04h", q);
            injected = touched & 16'hxxxx;
            #2 $write(" %b", q);
            injected = touched;
            #10 clk = 0;
            re = 0;
            #10 clk = 1;
            #10 if (ALWAYS_READ) injected = 0;
            #2 $display(" %04h %04h", q, delayed);
            #10 clk = 0;
        end
        $fclose(fd);

        // With no write in flight, perturb a different single output in each trial.
        re = 1;
        for (lane = 0; lane < 16; lane = lane + 1) begin
            #10 clk = 1;
            #2 injected = 1 << lane;
            #10 $display("R %0d %04h", lane, q);
            #10 clk = 0;
        end
    end
endmodule
