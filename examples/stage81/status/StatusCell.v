module StatusCell(input wire CK, CLR, SAVE, D, output reg Q);
    always @(posedge CK) begin
        if (CLR) Q <= 1'b0;
        else if (SAVE) Q <= D;
    end
endmodule
