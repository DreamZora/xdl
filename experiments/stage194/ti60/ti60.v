// Efinity core/periphery boundary. The PLL belongs to Interface Designer.
module ti60(
    input wire clk, input wire button_n, input wire pll_locked,
    output wire pll_rst_n, output wire led
);
    wire run_n;
    startup control(.button_n(button_n), .pll_locked(pll_locked),
                    .pll_rst_n(pll_rst_n), .run_n(run_n));
    yadan_blink divider(.clk(clk), .key_n(run_n), .led(led));
endmodule
