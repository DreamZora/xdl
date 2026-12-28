module LabReg(input wire CK, CLR, EN, D, output reg Q);
    always @(posedge CK)
        if (CLR) Q <= 1'b0;
        else if (EN) Q <= D;
endmodule
