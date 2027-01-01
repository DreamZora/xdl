`timescale 1ns/1ps
module bench;
    reg clk = 0, rst = 0, en = 0;
    wire [3:0] q;
    pulse_count dut (.clk(clk), .rst(rst), .en(en), .q(q));

    integer samples = 0;
    reg [3:0] expected;
    task step(input reset, input advance);
        begin
            rst = reset;
            en = advance;
            #25;
            if (samples && q !== expected)
                $fatal(1, "before %0d: expected %h, got %h", samples, expected, q);
            #25;
            clk = 1;
            if (reset) expected = 0;
            else if (advance) expected = expected + 1;
            #25;
            if (q !== expected)
                $fatal(1, "after %0d: expected %h, got %h", samples, expected, q);
            #25;
            clk = 0;
            samples = samples + 1;
        end
    endtask

    initial begin
        step(1, 1);
        repeat (15) step(0, 1);
        step(0, 0);
        repeat (5) step(0, 1);
        step(1, 1);
        step(0, 1);
        $display("PASS samples=%0d", samples);
        $finish;
    end
endmodule
