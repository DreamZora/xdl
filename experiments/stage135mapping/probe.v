// Test-only monitor for the 256x16 configuration of this particular RAM.
// The replay checker consumes only the resulting logical port observations.
module probe;
    reg clk, rst, re, we;
    reg [7:0] raddr, waddr;
    reg [15:0] wdata, mask;
    Ram dut(.clk(clk), .rst(rst), .re(re), .we(we), .raddr(raddr), .waddr(waddr),
            .wdata(wdata), .mask(mask));

    integer n, samples, b, input_fd, records;
    reg [15:0] physical_data, enabled;
    always @(posedge dut.\cells.0.0 .WCLK) begin
        samples = samples + 1;
        if (samples != n || dut.\cells.0.0 .WE !== 1'b1 ||
            dut.\cells.0.0 .WCLKE === 1'bx || dut.\cells.0.0 .WCLKE === 1'bz)
            $fatal(1, "invalid write clock or enable at edge %d", n);
        if (dut.\cells.0.0 .WCLKE) begin
            for (b = 0; b < 16; b = b+1) begin
                physical_data[b] = dut.\cells.0.0 .WDATA[{b[0],b[1],b[2],b[3]}];
                enabled[b] = ~dut.\cells.0.0 .MASK[{b[0],b[1],b[2],b[3]}];
            end
            if (records != 0) $write(",");
            records = records + 1;
            $write("[%0d,%0d,%0d,%0d]", 2*n, dut.\cells.0.0 .WADDR, physical_data & enabled, enabled);
        end
    end

    initial begin
        clk = 0;
        records = 0;
        samples = 0;
        input_fd = $fopen("inputs.txt", "r");
        $write("[");
        for (n = 1; n <= 10; n = n+1) begin
            if ($fscanf(input_fd, "%d%d%d%d%d%d%d", rst, re, raddr, we, waddr, wdata, mask) != 7)
                $fatal(1, "missing input");
            #10 clk = 1;
            #10 clk = 0;
        end
        if (samples != 10) $fatal(1, "incomplete physical calendar");
        $display("]");
    end
endmodule
