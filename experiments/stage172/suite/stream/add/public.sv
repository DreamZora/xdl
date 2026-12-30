module tb;
    reg clk = 0, rst, vi, mirror, ra, rb;
    reg [7:0] di;
    wire ri, va, vb;
    wire [7:0] da, db;
    Trial dut(.*);

    integer n = 0;
    reg [1:0] pending;
    reg [7:0] word;

    task check(input bit post, input bit ready);
        reg [7:0] a, b;
        begin
            a = pending[1] ? word : 0;
            b = pending[0] ? word : 0;
            if ({ri, va, vb, da, db} !== {ready, pending, a, b})
                $fatal(1, "step %0d clk=%b: ri va vb da db expected %b %b %b %h %h got %b %b %b %h %h",
                    n, post, ready, pending[1], pending[0], a, b, ri, va, vb, da, db);
        end
    endtask

    task tick(input bit reset, valid, copy_b, input [7:0] data,
              input [1:0] ready_ab, input [1:0] ri_pre_post,
              input [1:0] pending_after, input [7:0] word_after);
        begin
            {rst, vi, mirror, di, ra, rb} = {reset, valid, copy_b, data, ready_ab};
            #1;
            if (n != 0) check(0, ri_pre_post[1]);
            clk = 1; #1;
            pending = pending_after;
            word = word_after;
            check(1, ri_pre_post[0]);
            clk = 0; #1;
            n = n + 1;
        end
    endtask

    initial begin
        // rst, vi, mirror, di, ra/rb, ri before/after, valid A/B after, payload after
        tick(1, 1, 1, 8'hde, 2'b11, 2'b01, 2'b00, 8'h00);
        tick(0, 1, 0, 8'h54, 2'b00, 2'b10, 2'b10, 8'h54);
        tick(0, 1, 1, 8'h8f, 2'b01, 2'b00, 2'b10, 8'h54);
        tick(0, 1, 1, 8'h8f, 2'b10, 2'b10, 2'b11, 8'h8f);
        tick(0, 0, 0, 8'h00, 2'b01, 2'b00, 2'b10, 8'h8f);
        tick(0, 1, 1, 8'h63, 2'b11, 2'b11, 2'b11, 8'h63);
        tick(0, 1, 0, 8'hff, 2'b10, 2'b00, 2'b01, 8'h63);
        tick(0, 1, 0, 8'hff, 2'b10, 2'b00, 2'b01, 8'h63);
        tick(0, 1, 0, 8'hff, 2'b11, 2'b11, 2'b10, 8'hff);
        tick(0, 0, 1, 8'h5a, 2'b10, 2'b11, 2'b00, 8'h00);
        tick(0, 1, 1, 8'h80, 2'b00, 2'b10, 2'b11, 8'h80);
        tick(1, 1, 1, 8'hab, 2'b11, 2'b11, 2'b00, 8'h00);
        tick(0, 0, 0, 8'h02, 2'b01, 2'b11, 2'b00, 8'h00);
        $display("PASS");
        $finish;
    end
endmodule
