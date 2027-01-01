// Check the installed mapping model, independently of the target package.
module capture(input clk, input d, output reg q);
    always @(posedge clk)
        q <= d;
endmodule
