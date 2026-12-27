module ClockBoard(clk_src, clk_dst, rst_n, valid_in, ready_out, ready_in, valid_out);
    input clk_src, clk_dst, rst_n, valid_in, ready_out;
    output ready_in, valid_out;
    EventBridge bridge(.clk_src(clk_src), .clk_dst(clk_dst), .rst_n(rst_n),
                       .valid_in(valid_in), .ready_out(ready_out),
                       .ready_in(ready_in), .valid_out(valid_out));
endmodule
