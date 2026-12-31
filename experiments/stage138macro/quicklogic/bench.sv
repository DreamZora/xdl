`timescale 1ns/1ps
module bench;
    reg clk = 0, rst;
    reg [1:0] re, we;
    reg [15:0] addr;
    reg [31:0] data;
    reg [3:0] mask;
    wire [1:0] lg, rg, mg;
    wire lc, rc, mc;
    wire [31:0] lq, rq, mq;

    dual_port logical(.grant(lg), .collision(lc), .q(lq), .*);
    xc7_pair external_rtl(.grant(rg), .collision(rc), .q(rq), .*);
    mapped_pair dut(.grant(mg), .collision(mc), .q(mq), .*);

    // Yosys 0.52 swaps the logical ports. Unsplit x18 mode interleaves
    // even and odd addresses across two physical 1024 x 18 arrays.
    `define RAM dut.\mem.0.0
    `define EVEN `RAM .u1.uram
    `define ODD  `RAM .u2.uram
    wire [3:0] strobes = {`RAM .BE_A1_i, `RAM .BE_B1_i};
    wire [31:0] payload = {`RAM .WDATA_A1_i[15:0], `RAM .WDATA_B1_i[15:0]};
    wire [3:0] clocks = {`EVEN.clk_a, `EVEN.clk_b, `ODD.clk_a, `ODD.clk_b};

    reg [15:0] words [0:255];
    reg [31:0] response;
    reg [1:0] accepted;
    reg overlap;
    integer cycles = 0, grants = 0, simultaneous = 0, bytes = 0, writes = 0;
    integer events;

    task check_outputs;
        reg [34:0] expected;
        begin
            expected = {accepted, overlap, response};
            if (!clk && cycles == 1) begin
                // Cold q is unspecified. The mapped FF model powers up at zero.
                if ({lg,lc,rg,rc,mg,mc} !== {3{accepted,overlap}})
                    $fatal(1, "cycle 1 reset decision");
                $display("Before first reset: Xumi %h RTL %h mapped %h", lq, rq, mq);
            end else if ({lg,lc,lq} !== expected || {rg,rc,rq} !== expected || {mg,mc,mq} !== expected)
                $fatal(1, "cycle %0d clk=%b grant/collision/q expected %h Xumi %h RTL %h mapped %h",
                       cycles, clk, expected, {lg,lc,lq}, {rg,rc,rq}, {mg,mc,mq});
            $fwrite(events, "{\"inputs\":{\"clk\":%0d,\"rst\":%0d,\"re\":%0d,\"we\":%0d,\"addr\":%0d,\"data\":%0d,\"mask\":%0d}",
                    clk, rst, re, we, addr, data, mask);
            if (clk || cycles > 1)
                $fwrite(events, ",\"expect\":{\"grant\":%0d,\"collision\":%0d,\"q\":%0d}",
                        accepted, overlap, response);
            $fdisplay(events, "}");
        end
    endtask

    task check_word(input [7:0] index);
        reg [15:0] stored;
        begin
            stored = index[0] ? `ODD.ram[index[7:1]][15:0] : `EVEN.ram[index[7:1]][15:0];
            if (stored !== words[index])
                $fatal(1, "cycle %0d SRAM[%0d] expected %h actual %h", cycles, index, words[index], stored);
        end
    endtask

    // The SRAM model uses active-low enable, write and mask signals.
    // Each byte has an unused parity bit controlled by the same strobe.
    task check_bank(input [7:0] index, input [1:0] lanes,
                    input [9:0] actual, input ce_n, we_n, input [17:0] mask_n);
        begin
            if (ce_n !== 0 || actual !== {3'b000, index[7:1]} || we_n !== (lanes == 0) ||
                ~mask_n !== {lanes, {8{lanes[1]}}, {8{lanes[0]}}})
                $fatal(1, "cycle %0d SRAM row %0d expected lanes %b, got addr %h mask %h",
                       cycles, index, lanes, actual, mask_n);
        end
    endtask

    task tick(input reset, input [1:0] rd, wr, input [7:0] a, b,
              input [15:0] da, db, input [3:0] lanes);
        reg [1:0] ma, mb;
        reg [7:0] alternate;
        reg [3:0] physical;
        reg [31:0] values;
        integer i;
        begin
            cycles = cycles + 1;
            {rst, re, we, addr, data, mask} = {reset, rd, wr, b, a, db, da, lanes};
            ma = !reset && wr[0] ? lanes[1:0] : 0;
            mb = !reset && wr[1] ? lanes[3:2] : 0;
            overlap = a == b && (ma & mb) != 0;
            if (overlap) begin ma = 0; mb = 0; end
            accepted = {mb != 0, ma != 0};
            grants = grants + accepted[0] + accepted[1];

            // Trace the accepted bytes to the macro pins before the edge.
            alternate = a == b ? b ^ 8'd1 : b;
            physical = a == b ? {2'b0, ma | mb} : {mb, ma};
            values = data;
            for (i = 0; i < 2; i = i + 1)
                if (a == b && mb[i]) values[i*8+:8] = db[i*8+:8];
            #5;
            check_outputs();
            if (clocks !== 0 || {`RAM .REN_A1_i, `RAM .REN_B1_i} !== 2'b11 ||
                `RAM .ADDR_A1_i !== {3'b0, alternate, 4'b0} ||
                `RAM .ADDR_B1_i !== {3'b0, a, 4'b0} ||
                {`RAM .WEN_A1_i, `RAM .WEN_B1_i} !== {|physical[3:2], |physical[1:0]} ||
                strobes !== physical)
                $fatal(1, "cycle %0d macro clock, address or write strobe: expected %h actual %h",
                       cycles, physical, strobes);
            check_bank(a, a[0] ? 0 : physical[1:0],
                       `EVEN.addr_b, `EVEN.cen_b, `EVEN.wen_b, `EVEN.wmsk_b);
            check_bank(a, a[0] ? physical[1:0] : 0,
                       `ODD.addr_b, `ODD.cen_b, `ODD.wen_b, `ODD.wmsk_b);
            check_bank(alternate, alternate[0] ? 0 : physical[3:2],
                       `EVEN.addr_a, `EVEN.cen_a, `EVEN.wen_a, `EVEN.wmsk_a);
            check_bank(alternate, alternate[0] ? physical[3:2] : 0,
                       `ODD.addr_a, `ODD.cen_a, `ODD.wen_a, `ODD.wmsk_a);
            for (i = 0; i < 4; i = i + 1)
                if (strobes[i]) begin
                    if (payload[i*8+:8] !== values[i*8+:8])
                        $fatal(1, "cycle %0d macro data byte %0d", cycles, i);
                    bytes = bytes + 1;
                end
            writes = writes + `RAM .WEN_A1_i + `RAM .WEN_B1_i;
            simultaneous = simultaneous + (`RAM .WEN_A1_i && `RAM .WEN_B1_i);

            // Logical oracle has no banks or last-writer tags. Capture before
            // changing any byte, even when reading and writing the same word.
            if (reset) response = 0;
            else begin
                if (rd[0]) response[15:0] = words[a];
                if (rd[1]) response[31:16] = words[b];
            end
            for (i = 0; i < 2; i = i + 1) begin
                if (ma[i]) words[a][i*8+:8] = da[i*8+:8];
                if (mb[i]) words[b][i*8+:8] = db[i*8+:8];
            end
            clk = 1;
            #5;
            if (clocks !== 4'hf) $fatal(1, "cycle %0d SRAM clock high", cycles);
            check_outputs();
            check_word(a);
            check_word(alternate);
            clk = 0;
        end
    endtask

    task pair(input [7:0] a, b, input [15:0] da, db, input [3:0] lanes, input [1:0] rd);
        begin
            tick(0, rd, 3, a, b, da, db, lanes);
            if (overlap) begin
                tick(0, 0, 1, a, b, da, db, lanes);
                tick(0, 0, 2, a, b, da, db, lanes);
            end
        end
    endtask

    integer i;
    initial begin
        if (`RAM .MODE_BITS !== 81'h001402812480140140924 || `RAM .RAM_INIT !== {36864{1'bx}})
            $fatal(1, "expected uninitialized, unsplit, x18 TDP36K");
        events = $fopen("events.jsonl", "w");
        if (!events) $fatal(1, "events.jsonl");
        tick(1, 3, 3, 0, 0, 0, 0, 15);
        for (i = 0; i < 128; i = i + 1)
            pair(i, 255-i, 'h8100+i, 'h40ff-i, 15, 0);
        tick(1, 3, 3, 0, 255, 0, 0, 15);
        for (i = 0; i < 256; i = i + 1)
            pair(i, i, i*313, i*409, i%2 ? 6 : 9, i%4);
        for (i = 0; i < 256; i = i + 1)
            pair(i, i < 128 ? i : i^63, i*179, 'hfffe-i*239, i%16, 3);
        pair(0, 255, 'habcd, 'h3377, 15, 3);
        tick(1, 3, 3, 0, 255, 'hffff, 'hffff, 15);
        for (i = 0; i < 256; i = i + 1)
            tick(0, 3, 0, i, 255-i, 0, 0, 15);
        $fclose(events);
        $display("%0d cycles, %0d grants, %0d dual edges, %0d bytes, %0d macro writes",
                 cycles, grants, simultaneous, bytes, writes);
    end
endmodule
