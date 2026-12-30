// Independent behavioral reference: no initialization and no collision priority.
module score #(parameter W=9) (
    input wire edit_clk, edit_reset, play_clk, play_n, save,
    input wire [2:0] slot,
    input wire [W-1:0] mark, mask,
    input wire fetch,
    input wire [2:0] offset, stride,
    output reg [2:0] head,
    output reg [W-1:0] q
);
    reg [W-1:0] cells [0:7];
    integer k;
    always @(posedge edit_clk)
        if (save && !edit_reset)
            for (k=0; k<W; k=k+1)
                if (mask[k]) cells[slot][k] <= mark[k];

    always @(negedge play_clk) begin
        if (!play_n) begin
            q <= 0;
            head <= 0;
        end else if (fetch) begin
            q <= cells[(head + offset) & 3'd7];
            head <= head + stride;
        end
    end
endmodule
