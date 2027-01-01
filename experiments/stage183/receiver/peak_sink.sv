// Use a fixed export of the selected width, or bind W on a shared symbolic export.
module peak_sink #(parameter W = 8)(
    input wire clk, rst, valid, ready, last,
    input wire [W-1:0] amount,
    output wire [W-1:0] q,
    output wire pulse
);
    peak_port
`ifdef PARAMETRIC
        #(.W(W))
`endif
        dut(.clk(clk), .rst(rst), .valid(valid), .ready(ready), .last(last),
            .amount(amount), .q(q), .pulse(pulse));
endmodule
