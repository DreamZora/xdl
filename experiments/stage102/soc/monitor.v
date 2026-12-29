// Blocking MMIO adapter for the separate PicoRV32 receiver node.
`timescale 1ns/1ps
module monitor(input clk, input rst, input [7:0] data, input fire);
    wire trap, valid, instr;
    wire [31:0] addr, wdata;
    wire [3:0] we;
    reg [31:0] code [0:63];
    initial $readmemh("node.hex", code);

    reg [7:0] pending;
    reg occupied;
    wire receive = addr == 32'h1000 && we == 0 && !instr;
    wire ready = !receive || occupied;
    wire pop = valid && ready && receive;
    wire [31:0] rdata = receive ? {24'b0, pending} : code[addr[7:2]];

    picorv32 #(.ENABLE_COUNTERS(0), .ENABLE_COUNTERS64(0)) cpu (
        .clk(clk), .resetn(!rst), .trap(trap), .mem_valid(valid),
        .mem_instr(instr), .mem_ready(ready), .mem_addr(addr),
        .mem_rdata(rdata), .mem_wdata(wdata), .mem_wstrb(we),
        .irq(0), .pcpi_wr(1'b0), .pcpi_rd(0), .pcpi_wait(1'b0), .pcpi_ready(1'b0)
    );

    always @(posedge clk) begin
        if (rst)
            occupied <= 0;
        else begin
            if (trap !== 0)
                $display("NODE trap");
            if (pop) begin
                $display("NODE read %02x", pending);
                occupied <= 0;
            end
            if (fire) begin
                if (occupied && !pop)
                    $display("NODE overflow");
                pending <= data;
                occupied <= 1;
            end
            if (valid && ready && !receive) begin
                if (instr && we == 0 && addr < 256 && addr[1:0] == 0) begin
                    // Valid instruction fetch.
                end else if (!instr && we == 15)
                    $display("NODE store %08x %08x", addr, wdata);
                else
                    $display("NODE unexpected access");
            end
        end
    end
endmodule
