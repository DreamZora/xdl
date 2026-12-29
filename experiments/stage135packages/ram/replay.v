// Independent event_log oracle. Observe the actual inner SB_RAM40_4K, including
// the write accepted immediately before reset. The test bench drives only pads.
module tb;
    reg clk, rst, refresh, offer, freeze;
    reg [7:0] index, slot;
    reg [15:0] sample;
    wire [15:0] current, published;
    ram_dut dut(.clk(clk), .rst(rst), .refresh(refresh), .index(index),
                .offer(offer), .slot(slot), .sample(sample), .freeze(freeze),
                .current(current), .published(published));

    integer i, cycle, edges, writes, during_reset, accepted;
    reg pending;
    reg [7:0] address;
    reg [15:0] physical_word;
    reg [15:0] words[0:255];
    reg [15:0] item, report;

    always @(posedge dut.memory0.RAM.WCLK) begin
        edges = edges + 1;
        if (edges != cycle || dut.memory0.RAM.WE !== 1 || dut.memory0.RAM.WCLKE !== pending)
            $fatal(1, "cycle %0d: physical write enable expected %b got %b",
                   cycle, pending, dut.memory0.RAM.WCLKE);
        if (pending) begin
            if (dut.memory0.RAM.WADDR !== {3'b000, address} ||
                dut.memory0.RAM.WDATA !== physical_word || dut.memory0.RAM.MASK !== 16'd0)
                $fatal(1, "cycle %0d: wrong write address, data or mask", cycle);
            writes = writes + 1;
            if (rst) during_reset = during_reset + 1;
        end
    end

    task step;
        input reset, read, write, stop;
        input [7:0] src, dst;
        input [15:0] data;
        integer b;
        begin
            cycle = cycle + 1;
            rst = reset; refresh = read; offer = write; freeze = stop;
            index = src; slot = dst; sample = data;
            #10;
            if (cycle > 1 && (current !== item || published !== report))
                $fatal(1, "cycle %0d: outputs changed before rising edge", cycle);
            clk = 1;
            #10;
            if (edges != cycle) $fatal(1, "cycle %0d: missing physical write clock", cycle);
            report = reset ? 0 : item ^ (item >> 1);
            if (reset) item = 0;
            else if (read && !stop) item = words[src];
            if (current !== item || published !== report)
                $fatal(1, "cycle %0d: expected %h %h got %h %h", cycle, item, report, current, published);
            pending = write && !reset && !stop;
            if (pending) begin
                accepted = accepted + 1;
                words[dst] = data;
                address = dst;
                for (b = 0; b < 16; b = b + 1)
                    physical_word[{b[0], b[1], b[2], b[3]}] = data[b];
            end
            clk = 0;
            #10;
        end
    endtask

    initial begin
        cycle = 0; edges = 0; writes = 0; during_reset = 0; accepted = 0; pending = 0;
        for (i = 0; i < 256; i = i + 1) words[i] = 16'h5a91 + 16'h9e37 * i;
        #2 clk = 0;
        step(1, 1, 1, 0, 0, 0, 16'hdead);
        for (i = 0; i < 256; i = i + 1) step(0, 1, 0, 0, i, 0, 0);
        step(0, 0, 1, 0, 0, 83, 16'h1234);
        step(0, 1, 1, 1, 2, 83, 16'h9876);
        step(0, 1, 0, 0, 83, 0, 0);
        for (i = 0; i < 256; i = i + 1) step(0, 1, 1, 0, i, i, 16'hf05a ^ i * 257);
        step(1, 1, 1, 0, 255, 255, 16'hbad0);
        for (i = 0; i < 256; i = i + 1) step(0, 1, 0, 0, 255-i, 0, 0);
        step(0, 0, 0, 1, 0, 0, 0);
        if (pending || writes != accepted || during_reset != 1)
            $fatal(1, "pending or missing write at end");
        $display("cycles=%0d accepted=%0d physical_writes=%0d writes_on_reset=%0d", cycle, accepted, writes, during_reset);
    end
endmodule
