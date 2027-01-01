`timescale 1ns/1ps
module bench;
    reg clk;
    reg [3:0] x;
    wire [3:0] q;
    wire overflow;
    integer i, samples;
    reg [3:0] held;

    flags dut(.clk(clk), .x(x), .q(q), .overflow(overflow));

    task check;
        input integer phase;
        reg [2:0] sum;
        begin
            sum = {1'b0,x[2],x[0]} + {1'b0,x[3],x[1]};
            if (overflow !== sum[2]) begin
                $display("overflow row=%0d phase=%0d x=%0d got=%b expected=%b",
                         i, phase, x, overflow, sum[2]);
                $stop;
            end
            if (q !== held) begin
                $display("q row=%0d phase=%0d x=%0d got=%b expected=%b",
                         i, phase, x, q, held);
                $stop;
            end
            samples = samples + 1;
        end
    endtask

    initial begin
        clk = 0;
        samples = 0;
        for (i = 0; i < 16; i = i+1) begin
            x = i;
            #5;
            held = {x[1] | x[2], x[0] | x[3], x[2] ^ x[3], x[0] ^ x[1]};
            clk = 1;
            #5; check(0);
            x = x ^ 4'b0101;
            #15; check(1);
            clk = 0;
            #15; check(2);
        end
        $display("PASS samples=%0d", samples);
        $finish(0);
    end
endmodule
