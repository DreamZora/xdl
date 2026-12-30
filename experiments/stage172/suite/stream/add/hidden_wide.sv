module tb;
    reg clk = 0, rst, vi, mirror, ra, rb;
    reg [66:0] di;
    wire ri, va, vb;
    wire [66:0] da, db;
    Trial dut(.*);

    localparam [66:0] P = 67'h40000000000000001, Q = 67'h20000000080000000,
                      R = 67'h1ffffffffffffffff, S = 67'h0123456789abcdef0;
    integer n = 0;
    reg [1:0] pending;
    reg [66:0] word;

    task check(input bit ready);
        reg [66:0] a, b;
        begin
            a = pending[1] ? word : 0;
            b = pending[0] ? word : 0;
            if ({ri, va, vb, da, db} !== {ready, pending, a, b})
                $fatal(1, "step %0d clk=%b: ri va vb da db expected %b %b %b %h %h got %b %b %b %h %h",
                    n, clk, ready, pending[1], pending[0], a, b, ri, va, vb, da, db);
        end
    endtask

    task tick(input bit reset, valid, copy_b, input [66:0] data,
              input [1:0] ready_ab, input [1:0] ri_pre_post,
              input [1:0] pending_after, input [66:0] word_after);
        begin
            {rst, vi, mirror, di, ra, rb} = {reset, valid, copy_b, data, ready_ab};
            #1;
            if (n != 0) check(ri_pre_post[1]);
            clk = 1; #1;
            pending = pending_after;
            word = word_after;
            check(ri_pre_post[0]);
            clk = 0; #1;
            n = n + 1;
        end
    endtask

    initial begin
        // rst, vi, mirror, di, ra/rb, ri before/after, valid A/B after, payload after
        tick(1, 0, 0, S, 2'b00, 2'b01, 2'b00, 0);
        tick(0, 1, 1, P, 2'b11, 2'b11, 2'b11, P);
        tick(0, 1, 0, Q, 2'b00, 2'b00, 2'b11, P);
        tick(0, 1, 0, Q, 2'b10, 2'b00, 2'b01, P);
        tick(0, 1, 0, Q, 2'b01, 2'b10, 2'b10, Q);
        tick(0, 1, 1, R, 2'b10, 2'b10, 2'b11, R);
        tick(0, 1, 1, S, 2'b01, 2'b00, 2'b10, R);
        tick(0, 1, 1, S, 2'b10, 2'b10, 2'b11, S);
        tick(0, 0, 0, P, 2'b10, 2'b00, 2'b01, S);
        tick(1, 1, 1, Q, 2'b00, 2'b01, 2'b00, 0);
        tick(0, 1, 0, R, 2'b11, 2'b11, 2'b10, R);
        tick(0, 1, 1, P, 2'b11, 2'b11, 2'b11, P);
        tick(0, 1, 1, Q, 2'b11, 2'b11, 2'b11, Q);
        tick(0, 1, 1, R, 2'b11, 2'b11, 2'b11, R);
        tick(0, 0, 1, S, 2'b11, 2'b11, 2'b00, 0);
        $display("PASS");
        $finish;
    end
endmodule
