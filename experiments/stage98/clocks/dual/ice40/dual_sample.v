module dual_sample(input clk, rst_n, enable, d, output q);
    wire up, down;
    wire load = !rst_n | enable;
    wire value = rst_n & d;

    // On either edge the other bit is stable. This encoding makes q = value
    // whenever load is asserted, including a synchronous reset while disabled.
    SB_DFFE pos (.C(clk), .E(load), .D(value ^ down), .Q(up));
    SB_DFFNE neg (.C(clk), .E(load), .D(value ^ up), .Q(down));
    assign q = up ^ down;
endmodule
