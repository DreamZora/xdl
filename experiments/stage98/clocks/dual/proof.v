module proof(input clk, rst_n, enable, d, output ok);
    wire q;
    dual_sample dut(.clk(clk), .rst_n(rst_n), .enable(enable), .d(d), .q(q));

    reg initialized = 0;
    reg old_clk, old_q, reset, write, data;
    always @($global_clock) begin
        initialized <= 1;
        old_clk <= clk;
        old_q <= q;
        reset <= !rst_n;
        write <= enable;
        data <= d;
    end
    wire expected = clk == old_clk ? old_q : reset ? 1'b0 : write ? data : old_q;
    assign ok = !initialized || q == expected;
endmodule
