module legacy_bytes #(parameter integer N = 5) (
    input wire clk, rst, enable, framed,
    input wire [N-2:0] body, overhead,
    output reg [N-1:0] total
);
    wire [N-1:0] amount = {1'b0, body} + (framed ? {1'b0, overhead} : {N{1'b0}});

    always @(posedge clk) begin
        if (rst)
            total <= 0;
        else if (enable)
            total <= total + amount;
    end
endmodule
