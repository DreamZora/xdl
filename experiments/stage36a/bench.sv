`timescale 1ns/1ps
module tb;
    reg clk, rst, re, we;
    reg [7:0] raddr, waddr;
    reg [15:0] wdata, mask;
    wire [15:0] q;
`ifdef SOCKET
    // Test-side TQ144 socket, independent of the PCF and the memory model.
    Chip chip(
        .pin_21(clk), .pin_112(rst), .pin_113(re), .pin_114(we),
        .pin_1(raddr[0]), .pin_2(raddr[1]), .pin_3(raddr[2]), .pin_4(raddr[3]),
        .pin_7(raddr[4]), .pin_8(raddr[5]), .pin_9(raddr[6]), .pin_10(raddr[7]),
        .pin_11(waddr[0]), .pin_12(waddr[1]), .pin_19(waddr[2]), .pin_20(waddr[3]),
        .pin_22(waddr[4]), .pin_23(waddr[5]), .pin_24(waddr[6]), .pin_25(waddr[7]),
        .pin_26(wdata[0]), .pin_28(wdata[1]), .pin_29(wdata[2]), .pin_31(wdata[3]),
        .pin_32(wdata[4]), .pin_33(wdata[5]), .pin_34(wdata[6]), .pin_37(wdata[7]),
        .pin_38(wdata[8]), .pin_39(wdata[9]), .pin_41(wdata[10]), .pin_42(wdata[11]),
        .pin_43(wdata[12]), .pin_44(wdata[13]), .pin_45(wdata[14]), .pin_47(wdata[15]),
        .pin_48(mask[0]), .pin_49(mask[1]), .pin_50(mask[2]), .pin_52(mask[3]),
        .pin_56(mask[4]), .pin_58(mask[5]), .pin_60(mask[6]), .pin_61(mask[7]),
        .pin_62(mask[8]), .pin_63(mask[9]), .pin_64(mask[10]), .pin_67(mask[11]),
        .pin_68(mask[12]), .pin_70(mask[13]), .pin_71(mask[14]), .pin_73(mask[15]),
        .pin_74(q[0]), .pin_75(q[1]), .pin_76(q[2]), .pin_78(q[3]),
        .pin_79(q[4]), .pin_80(q[5]), .pin_81(q[6]), .pin_87(q[7]),
        .pin_88(q[8]), .pin_90(q[9]), .pin_91(q[10]), .pin_93(q[11]),
        .pin_94(q[12]), .pin_95(q[13]), .pin_96(q[14]), .pin_97(q[15])
    );
`else
    Ram chip(.*);
`endif
    integer fd, step;
    initial begin
        fd = $fopen("stimulus.txt", "r");
        if (!fd) $fatal(1, "no input");
        #2 clk = 0;
        for (step = 1; !$feof(fd); step = step+1) begin
            if ($fscanf(fd, "%h %h %h %h %h %h %h\n", rst, re, raddr, we, waddr, wdata, mask) != 7)
                $fatal(1, "invalid stimulus");
            #10;
            if (step > 1) $display("%0d P %b", step, q);
            #10 clk = 1;
            #10 $display("%0d S %b", step, q);
            #10 clk = 0;
        end
        $display("END %0d", step-1);
        $fclose(fd);
    end
endmodule
