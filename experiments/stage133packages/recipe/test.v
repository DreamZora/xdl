module Test;
    reg [1:0] x;
    wire [1:0] y;
    Mask dut(.x(x), .y(y));
    integer i;
    initial for (i = 0; i < 4; i = i + 1) begin
        x = i;
        #1;
        $display("%b -> %b", x, y);
    end
endmodule
