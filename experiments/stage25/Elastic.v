module Reference(input clk, rst, valid_in, ready_out, input [7:0] data_in,
                 output ready_in, valid_out, output [7:0] data_out);
    // A slot can consume its old value and accept a replacement at one edge.
    reg occupied;
    reg [7:0] slot;
    assign ready_in = !occupied || ready_out;
    assign valid_out = occupied;
    assign data_out = occupied ? slot : 8'h00;
    always @(posedge clk)
        if (rst) begin
            occupied <= 0;
            slot <= 0;
        end else if (valid_in && ready_in) begin
            slot <= data_in;
            occupied <= 1;
        end else if (ready_out)
            occupied <= 0;
endmodule

module Monitor(input clk, rst, valid_in, ready_out, input [7:0] data_in,
               input ready_in, valid_out, input [7:0] data_out,
               output reg xumi_trigger, output xumi_ok);
    reg [7:0] offered;
    always @(posedge clk) begin
        xumi_trigger <= !rst && valid_out && !ready_out;
        offered <= data_out;
    end
    assign xumi_ok = valid_out && data_out == offered;
endmodule
