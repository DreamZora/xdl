module pulse_counter(input clk, rst, take, input [3:0] step_in, output reg [3:0] q);
    always @(posedge clk) begin
        if (rst) q <= 4'b0;
        else if (take) q <= q + step_in;
    end
endmodule
