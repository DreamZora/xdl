`timescale 1ps/1ps
module Edges;
    reg source = 0, rst_n = 0;
    ClockBoard dut(.clk_src(source), .rst_n(rst_n), .valid_in(1'b1), .ready_out(1'b1));
    always #5000 source = !source;
    always @(posedge source) if (rst_n) $display("SOURCE %0d", $time);
    always @(posedge dut.clk_dst) if (rst_n) $display("RISE %0d", $time);
    always @(negedge dut.clk_dst) if (rst_n) $display("FALL %0d", $time);
    initial begin
        #10000 rst_n = 1;
        #79000 $finish;
    end
endmodule
