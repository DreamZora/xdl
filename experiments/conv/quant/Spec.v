// Independent signed specification. The bit above the binary point is the
// parity of floor(n / 256), even when n is negative. Adding 127 (if even)
// or 128 (if odd) before the arithmetic shift breaks exact ties toward even.
module Spec(input signed [31:0] value, input [2:0] lane, output [7:0] q);
    wire signed [35:0] bias = lane == 0 ? 36'sd128 : lane == 1 ? -36'sd128 :
                              lane == 2 ? 36'sd127 : lane == 3 ? -36'sd127 : 36'sd0;
    wire signed [35:0] n = (value + bias) * 36'sd3;
    wire signed [35:0] quant = (n + 36'sd127 + (n[8] ? 36'sd1 : 36'sd0)) >>> 8;
    assign q = quant > 36'sd127 ? 8'h7f : quant < -36'sd128 ? 8'h80 : quant[7:0];
endmodule
