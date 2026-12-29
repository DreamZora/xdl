module tb;
    reg [38:0] pins;
    wire wc, wrst, we, rc, rrst, re;
    wire [8:0] wa;
    wire [7:0] wd, mask, ra;
    wire [15:0] q;
    assign {wc, wrst, we, wa, wd, mask, rc, rrst, re, ra} = pins;
    `DUT dut(.wc(wc), .wrst(wrst), .we(we), .wa(wa), .wd(wd), .mask(mask),
             .rc(rc), .rrst(rrst), .re(re), .ra(ra), .q(q));
    integer fd, step;
    initial begin
        fd = $fopen("stimulus.txt", "r");
        step = 0;
        while ($fscanf(fd, "%b", pins) == 1) begin
            #10;
            step = step + 1;
            $write("%0d %b", step, q);
`ifdef TILE
            $write(" %b %b %b %b %b %b %b %b %b %b",
                   dut.`TILE.WCLK, dut.`TILE.WE, dut.`TILE.WCLKE,
                   dut.`TILE.WADDR, dut.`TILE.WDATA, dut.`TILE.MASK,
                   dut.`TILE.RCLK, dut.`TILE.RE, dut.`TILE.RCLKE, dut.`TILE.RADDR);
`endif
            $display("");
        end
        $display("END %0d", step);
    end
endmodule
