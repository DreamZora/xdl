// One arbitrary request at each rising edge. No reset or forced initial state.
module Check #(parameter W = 65, parameter CORRUPT = 0)(
    input clk, input [W-1:0] req, output mismatch
);
    wire [W-1:0] picked, answer;
    wire valid, multiple, any_r, many_r;
    reg [W-1:0] first;
    reg [W+1:0] expected;
    always @(posedge clk) begin
        first <= req;
        expected <= {answer, any_r, many_r};
    end
    Scan #(.W(W)) ref_scan(.prior(first), .replacement({W{1'b0}}),
        .mask({W{1'b0}}), .selected(answer), .valid(any_r), .multiple(many_r));
    // Drop just the highest request for the negative control.
    wire [W-1:0] pins = CORRUPT ? {1'b0, req[W-2:0]} : req;
    Probe dut(.clk(clk), .req(pins), .selected(picked), .valid(valid), .multiple(multiple));
    assign mismatch = expected != {picked, valid, multiple};
endmodule
