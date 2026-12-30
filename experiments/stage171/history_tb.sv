// Receiver-only example. Use one copy of design.sv, with no generated include files.
module tb;
    bit clk, rst, flush, en, valid;
    bit [64:0] data;
    wire [13:0] delayed3;
    wire [65:0] delayed2;

    Trial #(.W(13), .EXTRA(2), .TAG_MSB(1'b0)) a(
        .clk(clk), .rst(rst), .flush(flush), .en(en), .valid(valid),
        .data(data[12:0]), .frame(delayed3));
    Trial #(.W(65), .EXTRA(1), .TAG_MSB(1'b1)) b(
        .clk(clk), .rst(rst), .flush(flush), .en(en), .valid(valid),
        .data(data), .frame(delayed2));

    task sample(input [3:0] controls, input [64:0] payload,
                input [13:0] want3, input [65:0] want2);
        {rst, flush, en, valid} = controls;
        data = payload;
        #1 clk = 1;
        #1;
        if (delayed3 !== want3 || delayed2 !== want2)
            $fatal(1, "t=%0t expected %h %h, got %h %h",
                   $time, want3, want2, delayed3, delayed2);
        clk = 0;
    endtask

    initial begin
        // rst, flush, en, valid. The second frame has valid=0 but still carries data.
        sample(4'b1000, 0, 0, 0);
        sample(4'b0011, 65'h1_00000000_00000003, 0, 0);
        sample(4'b0010, 4, 0, 66'h3_00000000_00000003);
        sample(4'b0000, 5, 0, 66'h3_00000000_00000003);
        sample(4'b0011, 6, 7, 4);
        sample(4'b0011, 7, 8, 66'h2_00000000_00000006);
        sample(4'b0100, 0, 0, 0);
        $display("PASS: 13-bit and 65-bit histories");
        $finish;
    end
endmodule
