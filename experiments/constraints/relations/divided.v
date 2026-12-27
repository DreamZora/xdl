module ClockBoard(clk_src, rst_n, valid_in, ready_out, ready_in, valid_out);
    input clk_src, rst_n, valid_in, ready_out;
    output ready_in, valid_out;
    wire clk_dst, complement;
    sg13g2_inv_1 feedback(.A(clk_dst), .Y(complement));
    sg13g2_dfrbpq_1 divider(.CLK(clk_src), .RESET_B(rst_n), .D(complement), .Q(clk_dst));
    EventBridge bridge(.clk_src(clk_src), .clk_dst(clk_dst), .rst_n(rst_n),
                       .valid_in(valid_in), .ready_out(ready_out),
                       .ready_in(ready_in), .valid_out(valid_out));
endmodule
