module output_register(input clk, input d, output q);
    wire stored;
    ICESTORM_LC #(.DFF_ENABLE(1'b1), .LUT_INIT(16'haaaa)) data_ff
        (.I0(d), .CLK(clk), .O(stored));
    SB_IO #(.PIN_TYPE(6'b011001)) output_pin(.PACKAGE_PIN(q), .D_OUT_0(stored));
endmodule
