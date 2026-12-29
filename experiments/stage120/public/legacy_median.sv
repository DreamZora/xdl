module legacy_median #(parameter integer W = 16) (
    input logic signed [W-1:0] left, center, right,
    output logic signed [W-1:0] filtered,
    output logic replaced
);
    always_comb begin
        if (left <= center)
            filtered = center <= right ? center : (right <= left ? left : right);
        else
            filtered = left <= right ? left : (right <= center ? center : right);
        replaced = filtered != center;
    end
endmodule
