// Only F0 is used. No state, second truth output, carry or RAM.
module truth_probe(input a, b, c, d, output y);
    wire [1:0] result;
    EG_PHY_MSLICE #(
        .MODE("LOGIC"), .INIT_LUT0(`TABLE), .INIT_LUT1(16'h0000)
    ) element (
        .a({1'b0, a}), .b({1'b0, b}), .c({1'b0, c}), .d({1'b0, d}),
        .mi(2'b00), .ce(1'b0), .clk(1'b0), .sr(1'b0), .fci(1'b0), .f(result), .fx(), .q(), .fco(),
        .dpram_mode(1'b0), .dpram_di(2'b00), .dpram_we(1'b0),
        .dpram_waddr(4'b0000), .dpram_wclk(1'b0)
    );
    assign y = result[0];
endmodule
