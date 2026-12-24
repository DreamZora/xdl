`timescale 1ns/1ps
module compare;
    reg clk = 0, rst, en, d;
    wire rtl, direct, adapted;
    ShiftIn dut(.clk(clk), .rst(rst), .enable(en), .serial_in(d), .data_out(rtl));
    SB_DFFESR raw_cell(.C(clk), .R(rst), .E(en), .D(d), .Q(direct));
    SB_DFFESR with_reset(.C(clk), .R(rst), .E(en | rst), .D(d), .Q(adapted));

    task automatic step(input r, e, data);
        rst = r;
        en = e;
        d = data;
        #1 clk = 1;
        #1 clk = 0;
        #1;
    endtask

    integer i, differences = 0;
    reg previous, expected;
    initial begin
        for (i = 0; i < 16; i = i + 1) begin
            previous = i[3];
            step(1, 1, 0);
            step(0, 1, previous);
            if (rtl !== previous || direct !== previous || adapted !== previous)
                $fatal(1, "seed failed: %b", previous);
            step(i[2], i[1], i[0]);
            expected = rst ? 0 : (en ? d : previous);
            if (rtl !== expected || adapted !== expected)
                $fatal(1, "case %0d: expected=%b rtl=%b adapted=%b", i, expected, rtl, adapted);
            if (direct !== expected) begin
                if (!previous || !rst || en || direct !== 1'b1)
                    $fatal(1, "unexpected direct mismatch: %0d", i);
                $display("q=%b rst=%b en=%b d=%b rtl=%b direct=%b adapted=%b",
                         previous, rst, en, d, rtl, direct, adapted);
                differences = differences + 1;
            end
        end
        if (differences != 2) $fatal(1, "expected 2 direct mismatches, got %0d", differences);
        $display("PASS: rtl=16/16 adapted=16/16 direct=14/16");
        $finish;
    end
endmodule
