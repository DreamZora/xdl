module bench;
    reg clk = 0, rst;
    reg [1:0] re, we;
    reg [15:0] addr;
    reg [31:0] data;
    reg [3:0] mask;
    wire [1:0] grant;
    wire collision;
    wire [31:0] q;
    integer cycle = 0;
    integer failed = 0;
    reg [31:0] wanted, observed;

    xc7_pair dut(.*);
`ifdef MAPPED
    // Yosys 0.52 swaps the logical ports. Observe the primitive, not the RTL aliases.
    `define RAM dut.\mem.0.0
    wire [3:0] byte_we = {`RAM .WEA, `RAM .WEBWE[1:0]};
    wire [31:0] payload = {`RAM .DIADI, `RAM .DIBDI};
`else
    wire [1:0] xumi_grant;
    wire xumi_collision;
    wire [31:0] xumi_q;
    dual_port xumi(.grant(xumi_grant), .collision(xumi_collision), .q(xumi_q), .*);
`endif

    task tick(input reset, input [1:0] read_en, write_en, input [15:0] address,
              input [31:0] value, input [3:0] lanes, input [2:0] status,
              input [31:0] result, input [3:0] strobes, input [31:0] written);
        integer lane;
        begin
            cycle = cycle + 1;
            {rst, re, we, addr, data, mask} = {reset, read_en, write_en, address, value, lanes};
            #5;
            if ({collision, grant} !== status) $fatal(1, "cycle %0d: decision", cycle);
`ifdef MAPPED
            if ({`RAM .ENARDEN, `RAM .ENBWREN, `RAM .CLKARDCLK, `RAM .CLKBWRCLK} !== 4'b1100)
                $fatal(1, "cycle %0d: macro enables or clock low", cycle);
            if (byte_we !== strobes || `RAM .WEBWE[3:2] !== strobes[1:0] ||
                `RAM .ADDRBWRADDR !== {2'b0, addr[7:0], 4'b0} ||
                `RAM .ADDRARDADDR !== {2'b0, addr[15:9], addr[8] ^ (addr[15:8] == addr[7:0]), 4'b0})
                $fatal(1, "cycle %0d: macro address or strobes", cycle);
            for (lane = 0; lane < 4; lane = lane + 1)
                if (strobes[lane] && payload[lane*8 +: 8] !== written[lane*8 +: 8])
                    $fatal(1, "cycle %0d: macro byte %0d", cycle, lane);
`else
            if ({xumi_collision, xumi_grant} !== status) $fatal(1, "cycle %0d: Xumi decision", cycle);
`endif
            clk = 1;
            #5;
`ifdef MAPPED
            if ({`RAM .CLKARDCLK, `RAM .CLKBWRCLK} !== 2'b11)
                $fatal(1, "cycle %0d: macro clock high", cycle);
`else
            if (xumi_q !== result) $fatal(1, "cycle %0d: Xumi read %h, expected %h", cycle, xumi_q, result);
`endif
            if (!failed && q !== result) begin
                failed = cycle;
                wanted = result;
                observed = q;
            end
            clk = 0;
        end
    endtask

    initial begin
`ifdef MAPPED
        if (`RAM .RAM_MODE != "TDP" || `RAM .WRITE_MODE_A != "READ_FIRST" ||
            `RAM .WRITE_MODE_B != "READ_FIRST" || `RAM .DOA_REG != 0 || `RAM .DOB_REG != 0 ||
            `RAM .READ_WIDTH_A != 18 || `RAM .READ_WIDTH_B != 18 ||
            `RAM .WRITE_WIDTH_A != 18 || `RAM .WRITE_WIDTH_B != 18)
            $fatal(1, "wrong macro configuration");
`endif
        // rst,re,we,addr, data, mask, {collision,grant}, old q, physical strobes and bytes.
        tick(1,3,3,16'h0000,32'hffffffff,15,0,32'h00000000, 0,0);
        tick(0,0,3,16'hff00,32'habcd1234,15,3,32'h00000000,15,32'habcd1234);
        tick(0,3,3,16'hff00,32'h56789abc, 9,3,32'habcd1234, 9,32'h56789abc);
        tick(0,2,3,16'h0000,32'haa77eedd, 9,3,32'h12bc1234, 3,32'h0000aadd);
        tick(0,3,3,16'h0000,32'hffffffff, 7,4,32'haaddaadd, 0,0);
        tick(0,1,3,16'hffff,32'h11112222, 6,3,32'haadd56cd, 3,32'h00002211);
        tick(0,1,3,16'h00ff,32'h4321aa56, 3,1,32'haadd2211, 3,32'h0000aa56);
        tick(0,3,0,16'hff00,0,15,0,32'haa56aadd,0,0);
        tick(1,3,3,16'h00ff,0,15,0,32'h00000000,0,0);
        tick(0,3,2,16'hffff,32'hab340000,12,2,32'haa56aa56,3,32'h0000ab34);
        tick(0,3,0,16'h00ff,0,15,0,32'haaddab34,0,0);
`ifdef MAPPED
        $display("Mapped: %0d input pin checks; RAMB18E1 outputs %h %h",
                 cycle, `RAM .DOADO, `RAM .DOBDO);
`endif
        if (failed) $fatal(1, "cycle %0d: read %h, expected %h", failed, observed, wanted);
        $display("%0d cycles matched", cycle);
    end
endmodule
