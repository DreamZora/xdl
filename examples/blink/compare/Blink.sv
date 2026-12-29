module Blink #(
    parameter int CLK_HZ = 50_000_000, BLINK_HZ = 1
) (
    input logic clk, rst, output logic led
);
    localparam longint DIVISOR = 2 * longint'(BLINK_HZ);
    localparam int HALF = CLK_HZ / DIVISOR;
    localparam int WIDTH = HALF > 1 ? $clog2(HALF) : 1;

    if (CLK_HZ <= 0 || BLINK_HZ <= 0 || CLK_HZ % DIVISOR != 0)
        initial $fatal(1, "Expected a positive, exact divider");

    logic [WIDTH-1:0] count;
    logic lit;
    wire tick = count == HALF - 1;

    always_ff @(posedge clk) begin
        if (rst) begin
            count <= '0;
            lit <= 1'b0;
        end else begin
            count <= tick ? '0 : count + 1'b1;
            if (tick) lit <= !lit;
        end
    end
    assign led = lit;
endmodule
