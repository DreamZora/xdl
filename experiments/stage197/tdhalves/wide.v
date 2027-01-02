module truth_probe(input a, b, c, d, e, f,
`ifdef PAIR
                   input g,
`endif
                   output y);
    wire [1:0] low;
    EG_PHY_LSLICE #(
        .MODE("LOGIC"), .DEMUX0("D"), .DEMUX1("D"), .CMIMUX0("C"), .CMIMUX1("C"),
        .LSFMUX0("FUNC5"), .LSFMUX1("FUNC5"), .LSFXMUX0("FUNC6"),
        .INIT_LUTF0(`L0), .INIT_LUTG0(`L1), .INIT_LUTF1(`L2), .INIT_LUTG1(`L3)
    ) left (
        .a({a,a}), .b({b,b}), .c({c,c}), .d({d,d}), .e({e,e}), .mi({1'b0,f}),
        .ce(1'b0), .clk(1'b0), .sr(1'b0), .fci(1'b0), .f(), .fx(low), .q(), .fco(),
        .dpram_mode(), .dpram_di(), .dpram_we(), .dpram_waddr(), .dpram_wclk()
    );
`ifdef PAIR
    wire [1:0] high;
    wire [1:0] final_word;
    EG_PHY_LSLICE #(
        .MODE("LOGIC"), .DEMUX0("D"), .DEMUX1("D"), .CMIMUX0("C"), .CMIMUX1("C"),
        .LSFMUX0("FUNC5"), .LSFMUX1("FUNC5"), .LSFXMUX0("FUNC6"),
        .INIT_LUTF0(`H0), .INIT_LUTG0(`H1), .INIT_LUTF1(`H2), .INIT_LUTG1(`H3)
    ) right (
        .a({a,a}), .b({b,b}), .c({c,c}), .d({d,d}), .e({e,e}), .mi({1'b0,f}),
        .ce(1'b0), .clk(1'b0), .sr(1'b0), .fci(1'b0), .f(), .fx(high), .q(), .fco(),
        .dpram_mode(), .dpram_di(), .dpram_we(), .dpram_waddr(), .dpram_wclk()
    );
    EG_PHY_MSLICE #(
        .MODE("LOGIC"), .INIT_LUT0(16'he4e4), .INIT_LUT1(16'h0000)
    ) pick (
        .a({1'b0,g}), .b({1'b0,low[0]}), .c({1'b0,high[0]}), .d(2'b00),
        .ce(1'b0), .clk(1'b0), .sr(1'b0), .fci(1'b0), .mi(2'b00),
        .dpram_mode(1'b0), .dpram_di(2'b00), .dpram_we(1'b0),
        .dpram_waddr(4'b0000), .dpram_wclk(1'b0), .f(final_word), .fx(), .q(), .fco()
    );
    assign y = final_word[0];
`else
    assign y = low[0];
`endif
endmodule
