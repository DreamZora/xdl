`timescale 1ns/1ps
// Second simulation root, attached to the RAM in an independently decoded
// image. The host substitutes the one decoded instance path for __RAM__.
// No reference state comes from the DUT or the pin bench's scoreboard.
module ram_probe;
`ifdef LOOKUP
    localparam EDGES = 800, PAUSE = 289, WRITES = 121, BITS = 1936, READS = 756, HOLDS = 42;
    reg [7:0] index;
    wire [7:0] rd = index;
    wire [7:0] wr = index;
    wire [15:0] data = {index, bench.data};
    wire [15:0] lanes = 16'hffff;
    wire read_request = bench.step_in;
`else
    localparam EDGES = 1540, PAUSE = 259, WRITES = 736, BITS = 5952, READS = 1280, HOLDS = 257;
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
    // The physical write clock of SB_RAM40_4KNW is the *inverted*
    // WCLKN pin. Ignore its time-zero X->1 initialization only. Check both
    // sides of the wrapper; a same-polarity substitution cannot pass.
    integer pin_edges;
    time pin_at;
    always @(negedge __RAM__.WCLKN) if ($time > 0) begin
        pin_edges = pin_edges + 1;
        pin_at = $time;
    end
    always @(posedge __RAM__.RAM.WCLK) if ($time > 0) begin
        write_edges = write_edges + 1;
        write_at = $time;
        we = __RAM__.RAM.WE;
        wclke = __RAM__.RAM.WCLKE;
        write_addr = __RAM__.RAM.WADDR[7:0];
        mask = __RAM__.RAM.MASK;
        write_data = __RAM__.RAM.WDATA;
    end

    // Also catches writes to unselected rows, including during reset.
    task check_storage;
        integer row;
        begin
            for (row = 0; row < 256; row = row + 1)
                if (__RAM__.RAM.memory[row] !== words[row])
                    $fatal(1, "edge=%0d RAM[%0d] expected=%h got=%h",
                           cycle, row, words[row], __RAM__.RAM.memory[row]);
        end
    endtask

    time edge_at, falling_at;
    reg accepted;
    reg [7:0] captured_addr;
    reg [15:0] captured_data, captured_mask;
    integer committed_with_reset, paused;
    initial begin
        cycle = 0; reads = 0; holds = 0; writes = 0; bits = 0;
        read_edges = 0; write_edges = 0; pin_edges = 0; committed_with_reset = 0; paused = 0;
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
            // Independent reference sampled once on the logical edge.
            accepted = write_enable;
            captured_addr = wr;
            captured_data = data;
            captured_mask = lanes;
            #1;
            if (read_edges != cycle || read_at !== edge_at || write_edges != cycle-1 ||
                __RAM__.RCLK !== 1'b1 || __RAM__.WCLKN !== 1'b1 || __RAM__.RAM.WCLK !== 1'b0)
                $fatal(1, "edge=%0d RAM wrong rising phase R=%0d@%0t W=%0d@%0t",
                       cycle, read_edges, read_at, write_edges, write_at);
            if (rclke !== 1'b1 || re !== read_enable)
                $fatal(1, "edge=%0d expected RE=%b got=%b RCLKE=%b", cycle, read_enable, re, rclke);
            // No write has landed yet. Same-address reads see the old word
            // because the write is a separate physical event.
            check_storage;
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
`ifdef LOOKUP
            if (bench.rst) index = 0;
            else if (read_enable) index = index + 1;
`endif
            // The pin oracle already sampled the request. Change the live
            // inputs before the falling edge, including a newly asserted
            // reset after *every* accepted write. No change may cancel it.
            #1;
            bench.we = !bench.we;
            bench.rst = !bench.rst;
`ifdef LOOKUP
            bench.data = ~bench.data;
`else
            bench.waddr = ~bench.waddr;
            bench.wdata = ~bench.wdata;
            bench.mask = ~bench.mask;
`endif
            if (cycle == PAUSE) begin
                #40;
                if (!accepted || !bench.rst || bench.clk !== 1'b1 || write_edges != cycle-1 ||
                    __RAM__.RAM.WCLK !== 1'b0)
                    $fatal(1, "edge=%0d write must still be pending", cycle);
                check_storage;
                paused = paused + 1;
            end
            @(negedge bench.clk);
            falling_at = $time;
            if (accepted && bench.rst) committed_with_reset = committed_with_reset + (captured_mask != 0);
            #1;
            if (write_edges != cycle || pin_edges != cycle || write_at !== falling_at ||
                pin_at !== falling_at || read_edges != cycle || __RAM__.RCLK !== 1'b0 ||
                __RAM__.WCLKN !== 1'b0 || __RAM__.RAM.WCLK !== 1'b1)
                $fatal(1, "edge=%0d RAM wrong falling phase R=%0d@%0t W=%0d@%0t",
                       cycle, read_edges, read_at, write_edges, write_at);
            if (wclke !== 1'b1 || we !== accepted)
                $fatal(1, "edge=%0d expected WE=%b got=%b WCLKE=%b", cycle, accepted, we, wclke);
            if (accepted) begin
                if (write_addr !== captured_addr || mask !== ~captured_mask || write_data !== captured_data)
                    $fatal(1, "edge=%0d WADDR/MASK/WDATA expected=%h/%h/%h got=%h/%h/%h",
                           cycle, captured_addr, ~captured_mask, captured_data, write_addr, mask, write_data);
                words[captured_addr] = (words[captured_addr] & ~captured_mask) | (captured_data & captured_mask);
                if (captured_mask != 0) writes = writes + 1;
                for (i = 0; i < 16; i = i + 1)
                    bits = bits + captured_mask[i];
            end
            if (reads != 0 && __RAM__.RDATA !== expected_read)
                $fatal(1, "edge=%0d read output changed on write", cycle);
            check_storage;
        end
        if (paused != 1 || committed_with_reset != WRITES || writes != WRITES || bits != BITS || reads != READS || holds != HOLDS)
            $fatal(1, "RAM coverage writes=%0d bits=%0d reads=%0d holds=%0d",
                   writes, bits, reads, holds);
        $display("RAM edges=%0d writes=%0d bits=%0d reads=%0d holds=%0d falling=%0d reset_after_accept=%0d paused=%0d",
                 cycle, writes, bits, reads, holds, write_edges, committed_with_reset, paused);
    end
endmodule
