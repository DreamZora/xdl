module bench;
    parameter COUNT = 65548;
    reg clk = 0, rst;
    reg [7:0] a, b;
    wire [15:0] result;
    reg [15:0] expected, previous;
    reg [32:0] vectors [0:COUNT-1];
    integer i;
    Product dut(.*);
    initial begin
        $readmemh("vectors.hex", vectors);
        for (i=0; i<COUNT; i=i+1) begin
            {rst, a, b, expected} = vectors[i];
            #1;
            if (i && result !== previous) $fatal(1, "before edge %0d", i+1);
            clk = 1;
            #1;
            if (^expected === 1'bx || result !== expected)
                $fatal(1, "after edge %0d expected=%x result=%x", i+1, expected, result);
            previous = expected;
            clk = 0;
            #1;
        end
        $display("PASS %0d", COUNT);
    end
endmodule
