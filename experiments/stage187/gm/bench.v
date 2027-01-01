`timescale 1ns/1ps
module bench;
    localparam [15:0] TRUTH = 16'h5f6c;
    integer row;
    reg clk = 0;
    reg [3:0] pattern;
    wire q;
    tree_gate dut(.clk(clk), .a(pattern[0]), .b(pattern[1]),
                  .c(pattern[2]), .d(pattern[3]), .q(q));
    initial begin
        for (row = 0; row < 16; row = row + 1) begin
            pattern = row;
            #25;
            if (row != 0 && q !== TRUTH[row-1])
                $fatal(1, "before %0d: expected %b, got %b", row, TRUTH[row-1], q);
            #25;
            clk = 1;
            #25;
            if (q !== TRUTH[row])
                $fatal(1, "after %0d: expected %b, got %b", row, TRUTH[row], q);
            #25;
            clk = 0;
        end
        $display("PASS samples=16");
        $finish;
    end
endmodule
