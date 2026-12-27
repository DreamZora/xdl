module unknown_word;
    reg [7:0] word;
    wire [7:0] gray, binary;
    wire any_set, all_set, parity;
    Word dut(.data_in(word), .index(3'd0), .gray(gray), .binary(binary),
             .any_set(any_set), .all_set(all_set), .parity(parity));
    initial begin
        word = 8'b0000000x;
        #1;
        if (gray !== 8'b0000000x || binary !== 8'b0000000x ||
            {any_set, all_set, parity} !== 3'bx0x) $fatal(1, "unknown low bit");
        word = 8'bx0000000;
        #1;
        if (gray !== 8'bxx000000 || binary !== 8'bxxxxxxxx) $fatal(1, "unknown high bit");
        word = 8'b1x111111;
        #1;
        if ({any_set, all_set, parity} !== 3'b1xx) $fatal(1, "unknown reduction");
        $display("PASS");
    end
endmodule

module unknown_select;
    reg [1:0] idx;
    wire [1:0] data_out;
    wire valid;
    Select dut(.words(6'bxx10xx), .index(idx), .data_out(data_out), .valid(valid));
    initial begin
        idx = 1;
        #1;
        if ({valid, data_out} !== 3'b110) $fatal(1, "unselected lane leaked");
        idx = 3;
        #1;
        if ({valid, data_out} !== 3'b000) $fatal(1, "padding not zero");
        $display("PASS");
    end
endmodule
