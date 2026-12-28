// A single cold-start reset edge cannot erase older, unknown pipeline data.
module cold;
    reg clk = 0, rst = 1;
    wire [15:0] result;
    integer i;
    Product dut(.clk(clk), .rst(rst), .a(8'd2), .b(8'd5), .result(result));
    initial begin
        for (i = 0; i < 6; i = i+1) begin
            #1 clk = 1;
            #1 $display("%h", result);
            clk = 0;
            rst = 0;
        end
    end
endmodule
