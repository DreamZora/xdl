module receiver(
    input wire clk, rst, active, take, tail,
    input wire [7:0] payload,
    output wire pulse,
    output wire [7:0] code
);
`ifdef PARAMETRIC
`ifdef BLUE
    localparam USE_XOR = 1'b1;
`else
    localparam USE_XOR = 1'b0;
`endif
    digest #(.PARITY(USE_XOR)) fold (
`else
    digest fold (
`endif
        .clk(clk), .rst(rst), .active(active), .take(take),
        .tail(tail), .payload(payload), .pulse(pulse), .code(code)
    );
endmodule
