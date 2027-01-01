// Only F0 is used. No state, second truth output, carry or RAM.
module truth_probe(input a, b, c, d, output y);
    wire [1:0] result;
    EG_PHY_MSLICE #(
        .MODE("LOGIC"), .INIT_LUT0(`TABLE), .INIT_LUT1(16'h0000)
    ) element (
        .a({1'b0, a}), .b({1'b0, b}), .c({1'b0, c}), .d({1'b0, d}),
        .mi(), .ce(), .clk(), .sr(), .fci(), .f(result), .fx(), .q(), .fco(),
        .dpram_mode(), .dpram_di(), .dpram_we(), .dpram_waddr(), .dpram_wclk()
    );
    assign y = result[0];
endmodule
