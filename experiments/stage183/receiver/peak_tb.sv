// One independent load per width. Compare actual pins on BOTH sides of each edge.
module peak_lane #(parameter W = 8)(output reg done, output reg failed);
    reg clk, rst, valid, ready, last;
    reg [W-1:0] amount;
    wire [W-1:0] q;
    wire pulse;
    peak_sink #(.W(W)) sink(.*);
`ifdef XUMI_CHECK
    wire xumi_hit, xumi_checked, xumi_failed;
    XumiCheck_transfer
`ifdef PARAMETRIC
        #(.W(W))
`endif
        monitor(.clk(clk), .rst(rst), .valid(valid), .ready(ready), .last(last),
                .amount(amount), .q(q), .pulse(pulse), .xumi_hit(xumi_hit),
                .xumi_checked(xumi_checked), .xumi_failed(xumi_failed));
`endif
    localparam [W-1:0] MSB = 1 << (W-1);
    localparam [W-1:0] MAX = {W{1'b1}};
    integer cycle;
    reg [W:0] previous;

    task tick(input [3:0] flags, input [W-1:0] weight,
              input publish, input [W-1:0] expected);
        begin
            cycle = cycle + 1;
            {rst, valid, ready, last} = flags;
            amount = weight;
            #1;
            if (cycle > 1 && {pulse,q} !== previous) begin
                failed = 1;
                $display("DIFF %0d %0d before %b %0d", W, cycle, pulse, q);
            end
`ifdef XUMI_CHECK
            if (cycle == 1 || cycle == 2 || cycle == 12 || cycle == 13) begin
                if ({xumi_hit,xumi_checked,xumi_failed} !== 3'b000) failed = 1;
            end else if ({xumi_hit,xumi_checked,xumi_failed} !== 3'b110) failed = 1;
            $display("RULE %0d %0d %b", W, cycle, {xumi_hit,xumi_checked,xumi_failed});
`endif
            clk = 1;
            #1;
            if ({pulse,q} !== {publish,expected}) begin
                failed = 1;
                $display("DIFF %0d %0d after %b %0d", W, cycle, pulse, q);
            end
            previous = {publish,expected};
            clk = 0;
            #1;
        end
    endtask

    initial begin
        done = 0; failed = 0; clk = 0; cycle = 0;
        tick(4'b1111, MAX, 0, 0);
        tick(4'b0110, MSB, 0, 0);
`ifndef SHORT
        tick(4'b0101,   3, 0, 0);     // blocked tail
        tick(4'b0111,   3, 1, MSB);
        tick(4'b0011, MAX, 0, MSB);   // invalid word
        tick(4'b0111,   1, 1, 1);
        tick(4'b0111,   0, 1, 0);     // adjacent one-word groups
        tick(4'b0110,   2, 0, 0);
        tick(4'b0011,   4, 0, 0);
        tick(4'b0111, MAX, 1, MAX);
        tick(4'b0110, MAX, 0, MAX);
        tick(4'b1111,   2, 0, 0);     // abandon an open group
        tick(4'b0111,   4, 1, 4);
        tick(4'b0110,   3, 0, 4);
        tick(4'b0100,   7, 0, 4);
        tick(4'b0100,   7, 0, 4);
        tick(4'b0110,   7, 0, 4);
        tick(4'b0111,   6, 1, 7);
        tick(4'b0010,   0, 0, 7);
`endif
        $display("OBSERVED %0d %0d", W, 2*cycle-1);
        done = 1;
    end
endmodule

module tb;
`ifdef PARAMETRIC
    wire [2:0] done, failed;
    peak_lane #(.W(5))  narrow(done[0], failed[0]);
    peak_lane #(.W(8))  normal(done[1], failed[1]);
    peak_lane #(.W(11)) wide(done[2], failed[2]);
`else
    wire done, failed;
    peak_lane #(.W(`WIDTH)) single(done, failed);
`endif
    initial begin
        wait (&done);
        if (|failed) $fatal(1, "batch peak or transfer checker failed");
`ifdef SHORT
        $display("UNTRIGGERED");
`else
        $display("PASS");
`endif
        $finish;
    end
endmodule
