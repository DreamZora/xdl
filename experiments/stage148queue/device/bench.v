module tb;
    reg [18:0] pins;
    wire rst, vi, ro;
    wire [15:0] di;
    reg clk;
    wire ri, vo;
    wire [15:0] dout;
    wire [8:0] used;
    assign {rst, vi, di, ro} = pins;
    `DUT dut(.clk(clk), .rst(rst), .src_valid(vi), .src_data(di), .src_ready(ri),
             .dst_ready(ro), .dst_valid(vo), .dst_data(dout), .used(used));
    integer fd;
    reg [7:0] addr;
    initial begin
        clk = 0;
        fd = $fopen("stimulus.txt", "r");
        while ($fscanf(fd, "%b", pins) == 1) begin
            #10;
            $write("%b ", {ri, vo, dout, used});
`ifdef TILE
            addr = dut.`TILE.WADDR[7:0];
            $write("%b%b %b %b %b %b %b%b %b ", dut.`TILE.RCLK, dut.`TILE.WCLK,
                   dut.`TILE.WE, dut.`TILE.WCLKE, dut.`TILE.MASK,
                   dut.`TILE.WADDR, dut.`TILE.RE, dut.`TILE.RCLKE, dut.`TILE.RADDR);
            $write("%b ", dut.`TILE.WDATA);
`endif
            clk = 1;
            #10;
`ifdef TILE
            $write("%b%b %b ", dut.`TILE.RCLK, dut.`TILE.WCLK,
                   dut.`TILE.memory[addr]);
`endif
            $display("%b", {ri, vo, dout, used});
            clk = 0;
        end
    end
endmodule
