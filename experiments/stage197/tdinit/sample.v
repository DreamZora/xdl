// Controlled offline implementation only; all 48 pads use the comparison ADC, not a board pinout.
module init_probe(
    input clk, enable, write,
    input [8:0] addr,
    input [17:0] data,
    output [17:0] value
);
    EG_LOGIC_BRAM #(
        .MODE("SP"), .IMPLEMENT("9K"),
        .ADDR_WIDTH_A(9), .ADDR_WIDTH_B(9),
        .DATA_WIDTH_A(18), .DATA_WIDTH_B(18),
        .DATA_DEPTH_A(512), .DATA_DEPTH_B(512),
        .REGMODE_A("NOREG"), .WRITEMODE_A("NORMAL"),
        .BYTE_ENABLE(0), .INIT_FILE(`INIT_SOURCE)
    ) ram (
        .clka(clk), .cea(enable), .wea(write), .addra(addr),
        .dia(data), .doa(value), .bea(1'b1), .ocea(1'b1), .rsta(1'b0),
        .clkb(1'b0), .ceb(1'b0), .web(1'b0), .addrb(9'd0),
        .dib(18'd0), .dob(), .beb(1'b1), .oceb(1'b0), .rstb(1'b0)
    );
endmodule
