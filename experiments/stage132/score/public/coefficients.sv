// Three programmable pairs, one signed tap per enabled filter edge.
module coefficients(
    input logic clk, clear, enable, input logic [2:0] addr,
    input logic cfg_clk, cfg_rst, update, input logic [1:0] row,
    input logic [9:0] pair, mask,
    output wire signed [4:0] value
);
    logic [9:0] taps [0:2];
    logic [9:0] active;
    logic odd;

    always_ff @(posedge cfg_clk)
        if (update && !cfg_rst && row < 3)
            for (int i = 0; i < 10; i++)
                if (mask[i])
                    taps[row][i] <= pair[i];

    always_ff @(negedge clk) begin
        if (!clear) begin
            active <= 0;
            odd <= 0;
        end else if (enable) begin
            active <= addr < 6 ? taps[addr[2:1]] : 10'b0;
            odd <= addr[0];
        end
    end

    assign value = odd ? active[9:5] : active[4:0];
endmodule
