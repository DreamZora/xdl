// Two independent addresses; share write data so the interface fits QFN88.
// Only A's readback is used for the polarity verdict. Keep B's read port live.
module tdp (
    input clk,
    input enable_a, enable_b, write_a, write_b,
    input [10:0] addr_a, addr_b,
    input [15:0] data,
    output [15:0] result_a,
    output result_b_bit
);
`ifdef INVERT_B
    wire web = ~write_b;
`else
    wire web = write_b;
`endif
`ifdef TD_LOGICAL
    wire [15:0] result_b;
    EG_LOGIC_BRAM #(
        .MODE("DP"), .IMPLEMENT("32K"),
        .ADDR_WIDTH_A(11), .ADDR_WIDTH_B(11),
        .DATA_WIDTH_A(16), .DATA_WIDTH_B(16),
        .DATA_DEPTH_A(2048), .DATA_DEPTH_B(2048), .BYTE_ENABLE(0),
        .REGMODE_A("NOREG"), .REGMODE_B("NOREG"),
        .WRITEMODE_A("NORMAL"), .WRITEMODE_B("NORMAL")
    ) ram (
        .clka(clk), .cea(enable_a), .wea(write_a), .addra(addr_a),
        .dia(data), .doa(result_a), .bea(1'b1), .ocea(1'b1), .rsta(1'b0),
        .clkb(clk), .ceb(enable_b), .web(web), .addrb(addr_b),
        .dib(data), .dob(result_b), .beb(1'b1), .oceb(1'b1), .rstb(1'b0)
    );
    assign result_b_bit = result_b[0];
`else
    (* ram_style = "bram_32k" *) reg [15:0] store [0:2047];
    reg [15:0] qa, qb;
    always @(posedge clk)
        if (enable_a) begin
            if (write_a) store[addr_a] <= data;
            else qa <= store[addr_a];
        end
    always @(posedge clk)
        if (enable_b) begin
            if (web) store[addr_b] <= data;
            else qb <= store[addr_b];
        end
    assign result_a = qa;
    assign result_b_bit = qb[0];
`endif
endmodule
