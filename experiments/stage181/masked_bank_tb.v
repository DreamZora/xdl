`timescale 1ns/1ps
module bench;
    reg clk = 0, rst = 0, re = 0, we = 0;
    reg [10:0] addr;
    reg [9:0] data, mask;
    wire [9:0] q, prev;
    masked_bank dut (.clk(clk), .rst(rst), .re(re), .we(we), .addr(addr),
                     .data(data), .mask(mask), .q(q), .prev(prev));

    reg [9:0] reference [0:2047];
    reg [9:0] current, delayed;
    integer samples = 0, i;
    task step(input reset, input rd, input wr, input [10:0] a, input [9:0] d, input [9:0] m);
        integer b;
        begin
            rst = reset;
            re = rd;
            we = wr;
            addr = a;
            data = d;
            mask = m;
            #25;
            if (samples && {prev,q} !== {delayed,current})
                $fatal(1, "before %0d: expected %h, got %h", samples, {delayed,current}, {prev,q});
            #25;
            clk = 1;
            if (reset) begin
                current = 0;
                delayed = 0;
            end else begin
                delayed = current;
                if (wr) begin
                    for (b = 0; b < 10; b = b + 1)
                        if (m[b]) reference[a][b] = d[b];
                end else if (rd) current = reference[a];
            end
            #25;
            if ({prev,q} !== {delayed,current})
                $fatal(1, "after %0d: addr=%d expected %h, got %h", samples, addr,
                       {delayed,current}, {prev,q});
            #25;
            clk = 0;
            samples = samples + 1;
        end
    endtask

    initial begin
        for (i = 0; i < 2048; i = i + 1) reference[i] = i * 137 + 23;
        step(1, 1, 1, 0, 0, '1);
        for (i = 0; i < 2048; i = i + 1) step(0, 1, 0, i, 0, 0);
        step(0, 0, 0, 1, '1, '1);
        for (i = 0; i < 10; i = i + 1) begin
            step(0, 1, 1, i * 201, ~reference[i*201], 1 << i);
            step(0, 1, 0, i * 201, 0, 0);
        end
        step(0, 0, 1, 2047, '1, 'h155);
        step(0, 1, 0, 2047, 0, 0);
        step(0, 0, 1, 2047, 0, 'h2aa);
        step(0, 1, 1, 1024, 'h3aa, '1);
        step(0, 1, 1, 1024, 0, 0);
        step(1, 1, 1, 2047, 0, '1);
        for (i = 2047; i >= 0; i = i - 1) step(0, 1, 0, i, 0, 0);
        step(0, 0, 0, 0, 0, 0);
        $display("PASS samples=%0d", samples);
        $finish;
    end
endmodule
