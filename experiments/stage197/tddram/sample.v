// Standalone port fixture. No external latch or read enable.
module truth_probe(
    input a, b, c, d, clk, we,
    input [3:0] di, wa,
    output y, q1, q2, q3
);
    EG_LOGIC_DRAM16X4 #(
        .INIT_D0(`D0), .INIT_D1(`D1), .INIT_D2(`D2), .INIT_D3(`D3)
    ) rows (
        .di(di), .waddr(wa), .we(we), .wclk(clk),
        .raddr({d,c,b,a}), .do({q3,q2,q1,y})
    );
endmodule
