module peak #(
    parameter integer W = 6
) (
    input wire clk, rst, put, restart,
    input wire [W-1:0] sample,
    output reg [W-1:0] level,
    output reg changed
);
    always @(posedge clk) begin
        if (rst) begin
            level <= 0;
            changed <= 0;
        end else begin
            changed <= 0;
            if (put && (restart || sample > level)) begin
                level <= sample;
                changed <= (level != sample);
            end
        end
    end
endmodule
