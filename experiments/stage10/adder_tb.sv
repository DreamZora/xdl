module tb;
    reg clk = 0;
    reg [3:0] lhs, rhs;
    wire [4:0] sum;
    integer i;
    PipeAdd dut (clk, lhs, rhs, sum);
    initial begin
        // The first edge fills the operand registers. Flush the last sum.
        for (i = 0; i <= 256; i = i + 1) begin
            {lhs, rhs} = i[7:0];
            #1 clk = 1;
            #1;
            if (i == 0 && sum !== 5'bxxxxx) $fatal(1, "known initial sum %b", sum);
            if (i != 0 && sum !== ((i-1)/16 + (i-1)%16)) $fatal(1, "sample %d sum %b", i, sum);
            clk = 0;
        end
        $display("checked 256 sums");
    end
endmodule
