module Product(input clk, input [7:0] a,b, output reg [15:0] result);
    reg [15:0] product;
    always @(posedge clk) begin
        product <= a*b;
        result <= product;
    end
endmodule
