module tb;
    reg clk, rst, valid, cancel, upper;
    reg [3:0] slot;
    reg [7:0] octet;
    wire emit_valid;
    wire [3:0] label;
    wire [15:0] payload;
    wire [7:0] check;

`ifdef SOCKET
    Chip dut(
        .pin_21(clk), .pin_112(rst), .pin_113(valid), .pin_114(cancel),
        .pin_1(upper), .pin_2(emit_valid),
        .pin_3(slot[0]), .pin_4(slot[1]), .pin_7(slot[2]), .pin_8(slot[3]),
        .pin_9(octet[0]), .pin_10(octet[1]), .pin_11(octet[2]), .pin_12(octet[3]),
        .pin_19(octet[4]), .pin_20(octet[5]), .pin_22(octet[6]), .pin_23(octet[7]),
        .pin_24(label[0]), .pin_25(label[1]), .pin_26(label[2]), .pin_28(label[3]),
        .pin_29(payload[0]), .pin_31(payload[1]), .pin_32(payload[2]), .pin_33(payload[3]),
        .pin_34(payload[4]), .pin_37(payload[5]), .pin_38(payload[6]), .pin_39(payload[7]),
        .pin_41(payload[8]), .pin_42(payload[9]), .pin_43(payload[10]), .pin_44(payload[11]),
        .pin_45(payload[12]), .pin_47(payload[13]), .pin_48(payload[14]), .pin_49(payload[15]),
        .pin_50(check[0]), .pin_52(check[1]), .pin_56(check[2]), .pin_58(check[3]),
        .pin_60(check[4]), .pin_61(check[5]), .pin_62(check[6]), .pin_63(check[7])
    );
`else
    Join dut(.*);
`endif

    integer stimulus, step, count;
    initial begin
        stimulus = $fopen("stimulus.txt", "r");
        if (!stimulus) $fatal(1, "failed to open stimuli");
        clk = 0;
        step = 0;
        while (!$feof(stimulus)) begin
            count = $fscanf(stimulus, "%h %h %h %h %h %h\n", rst, valid, cancel, slot, upper, octet);
            if (count != 6) $fatal(1, "bad stimulus");
            step = step + 1;
            #10;
            if (step > 1) $display("%0d P %b %b %b %b", step, emit_valid, label, payload, check);
            #10 clk = 1;
            #10 $display("%0d S %b %b %b %b", step, emit_valid, label, payload, check);
            #10 clk = 0;
        end
        $display("END %0d", step);
    end
endmodule
