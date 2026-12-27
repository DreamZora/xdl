// Independent one-bit scan with no XDL instances or arithmetic priority formula.
module Scan #(parameter W = 8)(
    input [W-1:0] prior, replacement, mask,
    output [W-1:0] selected, output valid, multiple, changed
);
    wire [W-1:0] current;
    wire [W:0] seen, pair;
    assign seen[0] = 0;
    assign pair[0] = 0;
    genvar i;
    generate
        for (i = 0; i < W; i = i+1) begin : step
            assign current[i] = mask[i] ? replacement[i] : prior[i];
            assign selected[i] = current[i] && !seen[i];
            assign pair[i+1] = pair[i] || (current[i] && seen[i]);
            assign seen[i+1] = seen[i] || current[i];
        end
    endgenerate
    assign valid = seen[W];
    assign multiple = pair[W];
    assign changed = current != prior;
endmodule
