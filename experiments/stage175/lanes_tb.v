`timescale 1ns/1ps
// Count elapsed edges as an integer, reducing only the observable sums
// modulo 256. Both epochs exercise wraparound of each lane's state.
module bench;
    reg clk, rst;
    reg [7:0] data_a, data_b;
    wire [7:0] a, b, copy_a, copy_b;
    TraceTop dut(.clk(clk), .rst(rst), .data_a(data_a), .data_b(data_b),
                 .a(a), .b(b), .copy_a(copy_a), .copy_b(copy_b));

    integer cycle, samples, age;
    task observe;
        reg [7:0] left, right;
        begin
            left = data_a + age;
            right = data_b + 3 * age;
            if (a !== left || b !== right || copy_a !== left || copy_b !== right)
                $fatal(1, "cycle=%0d clk=%b expected=%h/%h got=%h/%h copies=%h/%h",
                       cycle, clk, left, right, a, b, copy_a, copy_b);
            samples = samples + 1;
        end
    endtask

    initial begin
        clk = 0;
        samples = 0;
        age = 0;
        for (cycle = 0; cycle < 522; cycle = cycle+1) begin
            rst = (cycle % 261 == 0);
            data_a = 13 * cycle + 4;
            data_b = 37 * cycle + 5;
            #3;
            if (cycle != 0) observe;
            #2 clk = 1;
            age = rst ? 0 : age + 1;
            #3 observe;
            #2 clk = 0;
        end
        $display("PASS samples=%0d", samples);
        $finish(0);
    end
endmodule
