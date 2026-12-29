module sensor #(parameter TOP_BIT = 4) (
    input CK, input CLEAR, input VALID,
    input signed [TOP_BIT:0] X, output signed [TOP_BIT:0] Q
);
    reg signed [TOP_BIT:0] state;
    always @(posedge CK)
        if (CLEAR) state <= 0;
        else if (VALID && X < state) state <= X;
    assign Q = state;
endmodule
