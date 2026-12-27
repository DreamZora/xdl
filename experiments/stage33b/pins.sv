module Pins(
    input sys_clk, io_clk, rst_n, wr,
    input [1:0] sel, input [8:0] data,
    inout gpio,
    output sampled, tx_ready, uart_tx, done, fault, wd_reset, cause
);
    wire gpio_i, gpio_o, gpio_oe;
    SB_IO #(.PIN_TYPE(6'b101001), .PULLUP(1'b0)) pad(
        .PACKAGE_PIN(gpio), .D_IN_0(gpio_i), .D_OUT_0(gpio_o), .OUTPUT_ENABLE(gpio_oe)
    );
    Peripheral dut(
        .sys_clk(sys_clk), .io_clk(io_clk), .rst_n(rst_n), .wr(wr), .sel(sel), .data(data),
        .gpio_i(gpio_i), .gpio_o(gpio_o), .gpio_oe(gpio_oe), .sampled(sampled),
        .tx_ready(tx_ready), .uart_tx(uart_tx), .done(done), .fault(fault),
        .wd_reset(wd_reset), .cause(cause)
    );
endmodule
