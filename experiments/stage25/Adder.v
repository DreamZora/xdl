module Reference(input [7:0] a, b, input cin, output [7:0] sum_out, output carry);
    assign {carry, sum_out} = {1'b0, a} + {1'b0, b} + cin;
endmodule

module Monitor(input [7:0] a, b, input cin, input [7:0] sum_out, input carry,
               output xdl_trigger, xdl_ok);
    assign xdl_trigger = cin;
    assign xdl_ok = {carry, sum_out} == ({1'b0, a} + {1'b0, b} + 9'd1);
endmodule
