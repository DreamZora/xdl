`timescale 1ns/1ps
module bench;
    reg clk, rst, enable;
    wire [2:0] q;
    counter dut(.clk(clk), .rst(rst), .enable(enable), .q(q));

    integer i, enabled;
    task observe;
        begin
            if (q !== enabled[2:0])
                $fatal(1, "tick=%0d clk=%b expected=%b actual=%b", i, clk, enabled[2:0], q);
        end
    endtask
    initial begin
        clk = 0;
        enabled = 0;
        for (i = 0; i < 48; i = i + 1) begin
            enable = i % 4 != 3;
            rst = i == 0 || i == 21;
            #4;
            if (i != 0) observe;
            #1 clk = 1;
            if (rst) enabled = 0;
            else if (enable) enabled = enabled + 1;
            #3 observe;
            #2 clk = 0;
        end
        $display("PASS samples=95");
        $finish(0);
    end
endmodule
