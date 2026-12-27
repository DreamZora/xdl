`timescale 1ps/1ps
module ClockTest;
    reg clk = 0, rst = 1;
    wire fast, locked, q;
    ClockHarness dut(.clk(clk), .rst(rst), .fast(fast), .locked(locked), .q(q));
    initial begin
        repeat (6) begin #10000 clk = 1; #10000 clk = 0; end
        #60000;
        repeat (5) begin #10000 clk = 1; #10000 clk = 0; end
        #50000;
        $display("END %0d", $time);
    end
    // Release only after a sampled reset edge. LOCK is not wired to reset.
    initial begin
        #52000 rst = 0;
        #100000 rst = 1;
        #80000 rst = 0;
    end
    always @(posedge clk) $display("REF %0d", $time);
    always @(locked) if ($time > 0) $display("LOCK %0d %b", $time, locked);
    always @(posedge fast) begin
        $display("RISE %0d %b", $time, locked);
        #1 $display("SINK %0d %b", $time, q);
    end
    always @(negedge fast) if ($time > 0) $display("FALL %0d", $time);
endmodule
