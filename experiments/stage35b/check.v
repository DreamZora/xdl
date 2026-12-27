// No assumptions on initial register values or later requests.
module Check #(parameter W = 65, parameter L = 2)(
    input clk, input [W-1:0] req, output mismatch
);
    wire [W-1:0] selected, winner;
    wire valid, multiple, occupied, many;
    reg [W-1:0] first;
    reg [W+1:0] expected [1:L];
    integer i;
    Probe dut(clk, req, selected, valid, multiple);
    Scan #(W) scan(first, {W{1'b0}}, {W{1'b0}}, winner, occupied, many, );
    always @(posedge clk) begin
        first <= req;
        expected[1] <= {winner, occupied, many};
        for (i = 2; i <= L; i = i+1) expected[i] <= expected[i-1];
    end
    assign mismatch = {selected, valid, multiple} != expected[L];
endmodule
