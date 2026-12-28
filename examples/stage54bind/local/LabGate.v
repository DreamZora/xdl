module LabGate(input wire [1:0] F, output wire Y);
    assign Y = F[1] & ~F[0];
endmodule
