// Each row includes independent expected values before and after the active edge.
module tb #(parameter W = 1, A = 1, N = 1, bit FALL = 0);
    reg [3 + 2*A + 6*W - 1:0] rows [0:N-1];
    reg clk = FALL;
    reg rst, re, we;
    reg [A-1:0] raddr, waddr;
    reg [W-1:0] wdata, mask, pre, post, pre_ff, post_ff;
    wire [W-1:0] base, trial, fitted_base, fitted_trial, no_hold, ignore_x;
    Base a(clk, rst, re, raddr, we, waddr, wdata, mask, base);
    Trial b(clk, rst, re, raddr, we, waddr, wdata, mask, trial);
    BaseFF c(clk, rst, re, raddr, we, waddr, wdata, mask, fitted_base);
    TrialFF d(clk, rst, re, raddr, we, waddr, wdata, mask, fitted_trial);
    Trial e(clk, rst, 1'b1, raddr, we, waddr, wdata, mask, no_hold);
    Trial f(clk, rst, re, raddr, we === 1'b1, waddr, wdata, mask, ignore_x);
    integer n, differences = 0, missed = 0, ignored = 0, unknown = 0;

    task check(input bit after_edge, input [W-1:0] want, want_ff);
        begin
            if (base !== want || trial !== want || fitted_base !== want_ff || fitted_trial !== want)
                $fatal(1, "row %0d after=%b inputs=%b want=%b base=%b trial=%b ff-want=%b ff-base=%b ff-trial=%b",
                    n+1, after_edge, {rst,re,raddr,we,waddr,wdata,mask},
                    want, base, trial, want_ff, fitted_base, fitted_trial);
        end
    endtask

    initial begin
        $readmemb("rows.bin", rows);
        for (n = 0; n < N; n = n + 1) begin
            {rst,re,raddr,we,waddr,wdata,mask,pre,post,pre_ff,post_ff} = rows[n];
            #1;
            check(0, pre, pre_ff);
            clk = !FALL;
            #1;
            check(1, post, post_ff);
            if (re !== 1'b0 && re !== 1'b1) unknown = unknown + 1;
            if (base !== fitted_base) begin
                if (!differences) $display("opt_dff %0d %b %b", n+1, base, fitted_base);
                differences = differences + 1;
            end
            if (!missed && no_hold !== post) begin
                $display("no_hold %0d %b %b", n+1, post, no_hold);
                missed = 1;
            end
            if (!ignored && ignore_x !== post) begin
                $display("ignore_x %0d %b %b", n+1, post, ignore_x);
                ignored = 1;
            end
            clk = FALL;
            #1;
        end
        $display("checked %0d %0d %0d", N, unknown, differences);
    end
endmodule
