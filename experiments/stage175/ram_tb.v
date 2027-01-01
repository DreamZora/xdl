`timescale 1ns/1ps
// Drive the stage39b 256-word calendar. Never read the DUT's image to
// establish the initial contents of the reference array.
module bench;
    reg clk, rst, re, we;
    reg [7:0] raddr, waddr;
    reg [15:0] wdata, mask;
    wire [15:0] q, delayed;
    Ram dut(.clk(clk), .rst(rst), .re(re), .raddr(raddr), .we(we),
            .waddr(waddr), .wdata(wdata), .mask(mask), .q(q), .delayed(delayed));

    integer cycle, samples, i;
    reg [15:0] words [0:255];
    reg [15:0] expected, previous;
    reg [7:0] address;
    reg [15:0] selection;

    function [15:0] initial_word;
        input [7:0] addr;
        begin
            initial_word = addr * 16'h9e37 + 16'h5a91;
        end
    endfunction

    task observe;
        begin
            if (q !== expected || delayed !== previous)
                $fatal(1, "cycle=%0d clk=%b raddr=%0d expected=%h/%h got=%h/%h",
                       cycle, clk, raddr, expected, previous, q, delayed);
            samples = samples + 1;
        end
    endtask

`ifdef MAPPED
    // In the selected 256x16 mapping the accepted write lands one rising
    // edge later, even if that edge resets the outputs. Masks are active low
    // and each physical lane index is the bit reversal of a logical index.
    integer write_edges, writes, written_bits, bit_index;
    reg [7:0] pending_addr;
    reg [15:0] pending_mask, pending_data;
    reg [15:0] enabled, actual;

    function [15:0] logical_order;
        input [15:0] physical;
        integer b;
        begin
            for (b = 0; b < 16; b = b+1)
                logical_order[b] = physical[{b[0], b[1], b[2], b[3]}];
        end
    endfunction

    always @(posedge dut.\cells.0.0 .WCLK) begin
        write_edges = write_edges + 1;
        if (write_edges != cycle || clk !== 1'b1 || dut.\cells.0.0 .WE !== 1'b1 ||
            (dut.\cells.0.0 .WCLKE !== 1'b0 && dut.\cells.0.0 .WCLKE !== 1'b1))
            $fatal(1, "cycle=%0d invalid RAM write clock or enable", cycle);
        enabled = dut.\cells.0.0 .WCLKE ? ~logical_order(dut.\cells.0.0 .MASK) : 16'h0;
        if (enabled !== pending_mask)
            $fatal(1, "cycle=%0d expected mask=%h got=%h", cycle, pending_mask, enabled);
        if (enabled != 0) begin
            actual = logical_order(dut.\cells.0.0 .WDATA);
            if (dut.\cells.0.0 .WADDR[7:0] !== pending_addr ||
                (actual & enabled) !== (pending_data & enabled))
                $fatal(1, "cycle=%0d wrong physical write to row %0d", cycle, pending_addr);
            writes = writes + 1;
            for (bit_index = 0; bit_index < 16; bit_index = bit_index+1)
                written_bits = written_bits + enabled[bit_index];
        end
    end
`endif

    task step;
        input reset, read_en;
        input [7:0] rd;
        input write_en;
        input [7:0] wr;
        input [15:0] data, selected;
        begin
            cycle = cycle + 1;
            rst = reset; re = read_en; raddr = rd;
            we = write_en; waddr = wr; wdata = data; mask = selected;
            #10;
            if (cycle > 1) observe;
            #10 clk = 1;
            #10;
`ifdef MAPPED
            if (write_edges != cycle)
                $fatal(1, "cycle=%0d missed physical write clock", cycle);
            if (pending_mask != 0 &&
                logical_order(dut.\cells.0.0 .memory[pending_addr]) !== words[pending_addr])
                $fatal(1, "cycle=%0d wrong stored word at row %0d", cycle, pending_addr);
            pending_addr = wr;
            pending_mask = write_en && !reset ? selected : 16'h0;
            pending_data = data;
`endif
            // At the pins a simultaneous read sees the merged new word.
            // The consumer always samples the preceding read result.
            if (reset) begin
                expected = 0;
                previous = 0;
            end else begin
                previous = expected;
                if (write_en)
                    words[wr] = (words[wr] & ~selected) | (data & selected);
                if (read_en) expected = words[rd];
            end
            observe;
            #10 clk = 0;
        end
    endtask

    initial begin
        clk = 0;
        cycle = 0;
        samples = 0;
`ifdef MAPPED
        pending_mask = 0;
        write_edges = 0;
        writes = 0;
        written_bits = 0;
        if (dut.\cells.0.0 .READ_MODE !== 0 || dut.\cells.0.0 .WRITE_MODE !== 0)
            $fatal(1, "expected 256x16 read and write modes");
`endif
        for (i = 0; i < 256; i = i+1)
            words[i] = initial_word(i);

        step(1, 1, 0, 1, 0, 0, 16'hffff);
        for (i = 0; i < 256; i = i+1)
            step(0, 1, i, 0, 0, 0, 16'hffff);

        // Alternate address halves. Stop reading immediately after each
        // collision, then make sure the write during that pause took effect.
        for (i = 0; i < 256; i = i+1) begin
            address = {i[0], i[7:1]};
            case (i % 8)
                0: selection = 16'h0000;
                1: selection = 16'hffff;
                2: selection = 16'haaaa;
                3: selection = 16'h5555;
                4: selection = 16'hff00;
                5: selection = 16'h00ff;
                6: selection = 16'h0001;
                7: selection = 16'h8000;
            endcase
            step(0, 1, address, 1, address, ~initial_word(address), selection);
            step(0, 0, address, 1, address, initial_word(address) ^ 16'h8135, 16'hffff);
            step(0, 1, address, 0, 0, 0, 16'hffff);
        end

        for (i = 0; i < 256; i = i+1)
            step(0, 1, i ^ 128, 1, i, ~initial_word(i), 16'h1 << (i % 16));
        step(1, 1, 0, 1, 0, 0, 16'hffff);
        step(1, 0, 255, 1, 255, 0, 16'hffff);
        for (i = 255; i >= 0; i = i-1)
            step(0, 1, i, 0, 0, 0, 16'hffff);
        step(0, 0, 0, 0, 0, 0, 16'hffff);

`ifdef MAPPED
        if (writes != 736 || written_bits != 5952)
            $fatal(1, "incomplete writes=%0d bits=%0d", writes, written_bits);
`endif
        $display("PASS samples=%0d", samples);
        $finish(0);
    end
endmodule
