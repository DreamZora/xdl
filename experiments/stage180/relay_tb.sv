// Independent SV consumer. Neither checker's history may affect its DUT.
module tb;
    reg clk, rst, watch;
    reg [7:0] a;
    reg [128:0] b;
    wire [7:0] left;
    wire [128:0] right;
    wire [2:0] ca, cb;
    localparam [128:0] HIGH = 129'd1 << 128;
    relay #(.W(6)) u8(.clk(clk), .rst(rst), .watch(watch), .d(a), .q(left));
    relay #(.W(127)) u129(.clk(clk), .rst(rst), .watch(watch), .d(b), .q(right));
    XumiCheck_pipeline #(.W(6)) check8(
        .clk(clk), .rst(rst), .watch(watch), .d(a), .q(left),
        .xumi_hit(ca[2]), .xumi_checked(ca[1]), .xumi_failed(ca[0]));
    XumiCheck_pipeline #(.W(127)) check129(
        .clk(clk), .rst(rst), .watch(watch), .d(b), .q(right),
        .xumi_hit(cb[2]), .xumi_checked(cb[1]), .xumi_failed(cb[0]));

    task tick(input [7:0] data8, input [128:0] data129, input [2:0] expected,
              input [7:0] value8, input [128:0] value129);
        begin
            a = data8;
            b = data129;
            #1;
            if (ca !== expected || cb !== expected)
                $fatal(1, "bad before checks: %b %b", ca, cb);
            clk = 1;
            #1;
            if (left !== value8 || right !== value129)
                $fatal(1, "bad after pins: %h %h", left, right);
            clk = 0;
        end
    endtask

    initial begin
        clk = 0;
        rst = 1;
        watch = 1;
        tick(0, 0, 3'b000, 0, 0);
        rst = 0;
        tick(8'hce, HIGH, 3'b000, 0, 0);
        tick(8'h47, 17, 3'b000, 8'hce, HIGH);
        tick(0, 0, 3'b110, 8'h47, 17);
        watch = 0;
        tick(3, 4, 3'b000, 0, 0);
        $display("PASS two instances");
        $finish;
    end
endmodule
