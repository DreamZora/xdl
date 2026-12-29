module gated_delay #(
    parameter integer W = 5,
    parameter integer T = 3
) (
    input wire clk, rst, advance, take, drop,
    input wire signed [W-1:0] sample,
    input wire [T-1:0] tag,
    output wire valid,
    output wire signed [W-1:0] reading,
    output wire [T-1:0] label
);
    reg [W+T:0] first, last;
    always @(posedge clk) begin
        if (rst) begin
            first <= 0;
            last <= 0;
        end else if (advance) begin
            first <= (take && !drop) ? {1'b1, sample, tag} : 0;
            last <= first;
        end
    end
    assign {valid, reading, label} = last;
endmodule
