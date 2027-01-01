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

`ifdef MAPPED
    // At the actual CC_BRAM_20K boundary, effective mask bits must be
    // accepted and committed on the requested edge (including reset cases).
    integer edges = 0, writes = 0, bits = 0, lane;
    wire [9:0] physical_mask = dut.\cells.0.0 .ena && dut.\cells.0.0 .wea
                               ? dut.\cells.0.0 .A_BM[9:0] : 0;
    always @(posedge dut.\cells.0.0 .clka) begin
        if (clk !== 1 || edges != samples)
            $fatal(1, "RAM write clock at %0d", samples);
        if (physical_mask !== (we && !rst ? mask : 10'b0))
            $fatal(1, "RAM write mask at %0d", samples);
        if (physical_mask != 0) begin
            if (dut.\cells.0.0 .addra !== addr * 10 ||
                (dut.\cells.0.0 .A_DI[9:0] & mask) !== (data & mask))
                $fatal(1, "RAM write data at %0d", samples);
            writes = writes + 1;
            for (lane = 0; lane < 10; lane = lane + 1) bits = bits + physical_mask[lane];
        end
        edges = edges + 1;
    end
`endif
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
`ifdef MAPPED
            if (edges != samples + 1 || dut.\cells.0.0 .memory[a*10 +: 10] !== reference[a])
                $fatal(1, "RAM word or missing clock at %0d", samples);
`endif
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
`ifdef MAPPED
        if (writes != 13 || bits != 30) $fatal(1, "RAM writes=%0d bits=%0d", writes, bits);
`endif
        $display("PASS samples=%0d", samples);
        $finish;
    end
endmodule
