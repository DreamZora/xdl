module Bench;
    reg [8:0] stimulus;
    wire [7:0] y;
    integer i;
    Braid dut(.a(stimulus[3:0]), .b(stimulus[7:4]), .swap(stimulus[8]), .y(y));
    initial begin
        for (i = 0; i < 512; i = i + 1) begin
            stimulus = i;
            #1 $display("%0d %08b", i, y);
        end
    end
endmodule
