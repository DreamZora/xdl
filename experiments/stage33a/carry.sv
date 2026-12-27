// Single full adder. For C=0,D=1, LUT4(96aa) computes A XOR B.
// Its low nibble (a) supplies A when A == B.
module probe;
    reg [2:0] pins;
    wire sum, carry;
    integer i;
    TRELLIS_COMB #(.MODE("CCU2"), .INITVAL(16'h96aa), .CCU2_INJECT1("NO")) dut(
        .A(pins[0]), .B(pins[1]), .C(1'b0), .D(1'b1),
        .FCI(pins[2]), .F(sum), .FCO(carry));
    initial begin
        for (i=0; i<8; i=i+1) begin
            pins = i;
            #1 $display("%b", {carry, sum});
        end
    end
endmodule
