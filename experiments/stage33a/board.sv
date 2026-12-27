module board(
    input sys_clk, rst_n,
    output uart_tx, done, fault, wd_reset,
    inout gpio
);
    wire gpio_i, gpio_o, gpio_oe;
    reg io_clk = 1'b0;
    always @(posedge sys_clk) io_clk <= ~io_clk;
    TRELLIS_IO #(.DIR("BIDIR")) pad(
        .B(gpio), .I(gpio_o), .T(~gpio_oe), .O(gpio_i)
    );
    R8Top mcu(
        .sys_clk(sys_clk), .io_clk(io_clk), .rst_n(rst_n),
        .gpio_i(gpio_i), .gpio_o(gpio_o), .gpio_oe(gpio_oe),
        .uart_tx(uart_tx), .done(done), .fault(fault), .wd_reset(wd_reset)
    );
endmodule
