// Capture the primitive's actual command at its own clock and inspect storage after NBA.
module tb;
    reg clk, rst, re, we;
    reg [7:0] raddr, waddr;
    reg [15:0] wdata, mask;
    wire [15:0] q, delayed;
    Ram chip(.*);

    integer fd, step;
    reg inject;
    reg permit;
    reg [10:0] address;
    reg [15:0] data, inhibit;
    reg [10:0] location;
    reg [15:0] old;
    reg [57:0] command;
    integer edges = 0;

    always @(posedge chip.\cells.0.0 .WCLK) begin
        edges <= edges + 1;
        location <= chip.\cells.0.0 .WADDR;
        old <= chip.\cells.0.0 .memory[chip.\cells.0.0 .WADDR[7:0]];
        command <= {chip.\cells.0.0 .RE, chip.\cells.0.0 .RCLKE, chip.\cells.0.0 .RADDR,
                    chip.\cells.0.0 .WE, chip.\cells.0.0 .WCLKE, chip.\cells.0.0 .MASK,
                    chip.\cells.0.0 .WADDR, chip.\cells.0.0 .WDATA};
    end

    initial begin
        fd = $fopen("drive.txt", "r");
        if (!fd) $fatal(1, "missing drive");
        clk = 0;
        for (step = 1; !$feof(fd); step = step+1) begin
            if ($fscanf(fd, "%h %h %h %h %h %h %h %h %h %h %h %h\n",
                        rst, re, raddr, we, waddr, wdata, mask, inject, permit, address, data, inhibit) != 12)
                $fatal(1, "invalid stimulus");
            #5;
            $write("%0d %b %b %b ", step, {rst,re,raddr,we,waddr,wdata,mask}, q, delayed);
            #5 clk = 1;
            #5;
            $write("%0d %b %b %b %b %b %b %b ", edges, {chip.\cells.0.0 .WCLK, chip.\cells.0.0 .RCLK},
                   command, old, chip.\cells.0.0 .memory[location[7:0]], chip.\cells.0.0 .RDATA, q, delayed);
            #5 clk = 0;
            #5;
            $display("%b %b %b", {chip.\cells.0.0 .WCLK, chip.\cells.0.0 .RCLK}, q, delayed);
        end
        $fclose(fd);
    end
endmodule
