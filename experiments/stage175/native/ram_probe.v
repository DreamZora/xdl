`timescale 1ns/1ps
// Second simulation root, attached to the RAM in an independently decoded
// image. The host substitutes the one decoded instance path for __RAM__.
// No reference state comes from the DUT or the pin bench's scoreboard.
module ram_probe;
`ifdef LOOKUP
    localparam EDGES = 800, WRITES = 121, BITS = 1936, READS = 756, HOLDS = 42;
    reg [7:0] index;
    wire [7:0] rd = index;
    wire [7:0] wr = index;
    wire [15:0] data = {index, bench.data};
    wire [15:0] lanes = 16'hffff;
    wire read_request = bench.step_in;
`else
    localparam EDGES = 1540, WRITES = 736, BITS = 5952, READS = 1280, HOLDS = 257;
    wire [7:0] rd = bench.raddr;
    wire [7:0] wr = bench.waddr;
    wire [15:0] data = bench.wdata;
    wire [15:0] lanes = bench.mask;
    wire read_request = bench.re;
`endif
    wire read_enable = read_request && !bench.rst;
    wire write_enable = bench.we && !bench.rst;
    reg [15:0] words [0:255];
    reg [15:0] expected_read;
    integer cycle, reads, holds, writes, bits, i;

    // Capture actual RAM pins on their own edges, before the address
    // register or any other producer can advance to the following sample.
    integer read_edges, write_edges;
    time read_at, write_at;
    reg re, we, rclke, wclke;
    reg [7:0] read_addr, write_addr;
    reg [15:0] mask, write_data;
    always @(posedge __RAM__.RCLK) begin
        read_edges = read_edges + 1;
        read_at = $time;
        re = __RAM__.RE;
        rclke = __RAM__.RCLKE;
        read_addr = __RAM__.RADDR[7:0];
    end
    always @(posedge __RAM__.WCLK) begin
        write_edges = write_edges + 1;
        write_at = $time;
        we = __RAM__.WE;
        wclke = __RAM__.WCLKE;
        write_addr = __RAM__.WADDR[7:0];
        mask = __RAM__.MASK;
        write_data = __RAM__.WDATA;
    end

    // Also catches writes to unselected rows, including during reset.
    task check_storage;
        integer row;
        begin
            for (row = 0; row < 256; row = row + 1)
                if (__RAM__.memory[row] !== words[row])
                    $fatal(1, "edge=%0d RAM[%0d] expected=%h got=%h",
                           cycle, row, words[row], __RAM__.memory[row]);
        end
    endtask

    time edge_at;
    initial begin
        cycle = 0; reads = 0; holds = 0; writes = 0; bits = 0;
        read_edges = 0; write_edges = 0;
`ifdef LOOKUP
        index = 0;
`endif
        for (i = 0; i < 256; i = i + 1)
            words[i] = 16'h9e37 * i + 16'h5a91;
        #1;
        if (__RAM__.READ_MODE !== 0 || __RAM__.WRITE_MODE !== 0)
            $fatal(1, "expected 256x16 RAM");
        check_storage;
        repeat (EDGES) begin
            @(posedge bench.clk);
            cycle = cycle + 1;
            edge_at = $time;
            #1;
            if (read_edges != cycle || write_edges != cycle ||
                read_at !== edge_at || write_at !== edge_at ||
                __RAM__.RCLK !== 1'b1 || __RAM__.WCLK !== 1'b1)
                $fatal(1, "edge=%0d RAM clock mismatch R=%0d@%0t W=%0d@%0t",
                       cycle, read_edges, read_at, write_edges, write_at);
            if (rclke !== 1'b1 || wclke !== 1'b1 || re !== read_enable || we !== write_enable)
                $fatal(1, "edge=%0d expected RE/WE=%b/%b got=%b/%b RCLKE/WCLKE=%b/%b",
                       cycle, read_enable, write_enable, re, we, rclke, wclke);

            // The raw primitive returns the old word on a collision. Any
            // forwarding visible at the user pins belongs outside this RAM.
            if (read_enable) begin
                if (read_addr !== rd)
                    $fatal(1, "edge=%0d RADDR expected=%h got=%h", cycle, rd, read_addr);
                expected_read = words[rd];
                reads = reads + 1;
            end else if (!bench.rst) begin
                holds = holds + 1;
            end
            if (reads != 0 && __RAM__.RDATA !== expected_read)
                $fatal(1, "edge=%0d RE=%b RDATA expected=%h got=%h",
                       cycle, re, expected_read, __RAM__.RDATA);
            if (write_enable) begin
                if (write_addr !== wr || mask !== ~lanes || write_data !== data)
                    $fatal(1, "edge=%0d WADDR/MASK/WDATA expected=%h/%h/%h got=%h/%h/%h",
                           cycle, wr, ~lanes, data, write_addr, mask, write_data);
                words[wr] = (words[wr] & ~lanes) | (data & lanes);
                if (lanes != 0) writes = writes + 1;
                for (i = 0; i < 16; i = i + 1)
                    bits = bits + lanes[i];
            end
            check_storage;
`ifdef LOOKUP
            if (bench.rst) index = 0;
            else if (read_enable) index = index + 1;
`endif
        end
        if (writes != WRITES || bits != BITS || reads != READS || holds != HOLDS)
            $fatal(1, "RAM coverage writes=%0d bits=%0d reads=%0d holds=%0d",
                   writes, bits, reads, holds);
        $display("RAM edges=%0d writes=%0d bits=%0d reads=%0d holds=%0d",
                 cycle, writes, bits, reads, holds);
    end
endmodule
