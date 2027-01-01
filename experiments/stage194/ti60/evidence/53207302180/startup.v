module startup(  // xumi:ti60/startup.xum:2:8
    input wire button_n,  // xumi:2:19
    input wire pll_locked,  // xumi:2:37
    output wire pll_rst_n,  // xumi:2:58
    output wire run_n  // xumi:2:78
);
    assign pll_rst_n = button_n;  // xumi:3:23
    assign run_n = (button_n & pll_locked);  // xumi:4:28
endmodule
