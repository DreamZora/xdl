// Explicitly use an LSLICE's six-input path alongside both DRAM halves.
    wire [1:0] joined;
    EG_PHY_LSLICE #(
        .MODE("LOGIC"), .DEMUX0("D"), .DEMUX1("D"), .CMIMUX0("C"), .CMIMUX1("C"),
        .LSFMUX0("FUNC5"), .LSFMUX1("FUNC5"), .LSFXMUX0("FUNC6"),
        .INIT_LUTF0(16'h0962), .INIT_LUTG0(16'hA6C5),
        .INIT_LUTF1(16'h83B2), .INIT_LUTG1(`HIGH)
    ) logic_cell (
        .a({a,a}), .b({b,b}), .c({c,c}), .d({d,d}), .e({e,e}), .mi({1'b0,f}),
        .ce(1'b0), .clk(1'b0), .sr(1'b0), .fci(1'b0), .f(), .fx(joined), .q(), .fco(),
        .dpram_mode(), .dpram_di(), .dpram_we(), .dpram_waddr(), .dpram_wclk()
    );
    assign function_q = joined[0];
endmodule
