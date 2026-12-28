// Physical lane 0 carries the most significant pair.
module LaneSwitch(
    input wire [3:0] P, Q,
    input wire S,
    output wire [3:0] D, E
);
    assign {E, D} = S ? {P, Q} : {Q, P};
endmodule
