module LabTagged(input wire CK, CLR, EN, D, TAG, output wire Q, TAG_Q);
    reg [1:0] head, tail;
    always @(posedge CK) begin
        if (CLR) begin
            head <= 2'b10;
            tail <= 2'b10;
        end else if (EN) begin
            head <= {TAG, D};
            tail <= head;
        end
    end
    assign {TAG_Q, Q} = tail;
endmodule
