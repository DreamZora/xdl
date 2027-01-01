`timescale 1ns/1ps
module sentinel;
    reg clk = 0;
    reg enable_a, enable_b, write_a, write_b;
    reg [10:0] addr_a, addr_b;
    reg [15:0] data;
    wire [15:0] result_a;
    wire result_b_bit;
    tdp dut(.*);

    task automatic beat(input ea, eb, wa, wb, input [10:0] addr, input [15:0] word);
        begin
            enable_a = ea;
            enable_b = eb;
            write_a = wa;
            write_b = wb;
            addr_a = ea ? addr : 0;
            addr_b = ea ? 0 : addr;
            data = word;
            #21 clk = 1;
            #21 clk = 0;
        end
    endtask

    task automatic check_a(input [10:0] addr, input [15:0] expected);
        begin
            beat(1, 0, 0, 0, addr, 16'hBEEF);
            if (result_a !== expected)
                $fatal(1, "A[%h] expected %h got %h", addr, expected, result_a);
            $display("A[%h]=%h", addr, result_a);
        end
    endtask

    initial begin
        beat(1, 0, 1, 0, 11'h12D, 16'h3C69);
        beat(1, 0, 1, 0, 11'h652, 16'hA5F0);
        check_a(11'h12D, 16'h3C69);
        check_a(11'h652, 16'hA5F0);
        beat(0, 1, 0, 0, 11'h12D, 16'h92E7);
        beat(0, 1, 0, 1, 11'h652, 16'h58CB);
        // Neither polarity may change the memory while B is disabled.
        beat(0, 0, 0, 0, 11'h12D, 16'hD73B);
        beat(0, 0, 0, 1, 11'h652, 16'h3E75);
`ifdef EXPECT_LOW
        check_a(11'h12D, 16'h92E7);
        check_a(11'h652, 16'hA5F0);
`else
        check_a(11'h12D, 16'h3C69);
        check_a(11'h652, 16'h58CB);
`endif
        $finish;
    end
endmodule
