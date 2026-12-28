module LabFalling(input wire CK, CLR, input wire [1:0] D, output wire [1:0] Q);
    reg [5:0] history;
    always @(negedge CK)
        if (CLR) history <= 6'b101010;
        else history <= {history[3:0], D};
    assign Q = history[5:4];
endmodule
