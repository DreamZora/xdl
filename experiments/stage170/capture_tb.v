// Self-contained Verilog-2005 consumer for the fixed 13-bit, three-sample history.
module tb;
    reg clk, rst, flush, en, valid;
    reg [12:0] data;
    wire [13:0] frame;
    integer row, errors;
    reg [13:0] previous;
    capture dut(.clk(clk), .rst(rst), .flush(flush), .en(en), .valid(valid), .data(data), .frame(frame));

`ifdef XUMI_CHECK
    wire [2:0] tag_check, clear_check, hold_check;
`define PORTS .clk(clk), .rst(rst), .flush(flush), .en(en), .valid(valid), .data(data), .frame(frame)
    XumiCheck_low_tag tagger(`PORTS, .xumi_hit(tag_check[2]), .xumi_checked(tag_check[1]),
                           .xumi_failed(tag_check[0]));
    XumiCheck_cleared clearer(`PORTS, .xumi_hit(clear_check[2]), .xumi_checked(clear_check[1]),
                            .xumi_failed(clear_check[0]));
    XumiCheck_held holder(`PORTS, .xumi_hit(hold_check[2]), .xumi_checked(hold_check[1]),
                        .xumi_failed(hold_check[0]));
`undef PORTS
`endif

    task tick;
        input [3:0] controls;  // rst, flush, en, valid
        input [12:0] payload;
        input [13:0] expected;
        begin
            row = row + 1;
            {rst, flush, en, valid} = controls;
            data = payload;
            #2;
            if (row > 1 && frame !== previous) begin
                $display("MISMATCH %0d before %0d %0d", row, previous, frame);
                errors = errors + 1;
            end
`ifdef XUMI_CHECK
            $display("CHECK %0d %b %b %b", row, tag_check, clear_check, hold_check);
            if ({tag_check[0], clear_check[0], hold_check[0]} !== 3'b000)
                errors = errors + 1;
`endif
            clk = 1;
            #2;
            if (frame !== expected) begin
                $display("MISMATCH %0d after %0d %0d", row, expected, frame);
                errors = errors + 1;
            end
            previous = expected;
            clk = 0;
        end
    endtask

    initial begin
        clk = 0; row = 0; errors = 0;
        tick(4'b1011, 8191, 0);
        tick(4'b0011,    0, 0);
`ifndef SHORT
        tick(4'b0011,    0, 0);
        tick(4'b0011,    0, 1);
        tick(4'b0101, 8191, 0);
        tick(4'b0001, 8191, 0);
        tick(4'b0010, 8191, 0);
        tick(4'b0010, 8191, 0);
        tick(4'b0010, 8191, 16382);
        tick(4'b0001,    0, 16382);
        tick(4'b0111,    0, 0);
        tick(4'b1001, 8191, 0);
        // Additional samples
`endif
        if (errors == 0) $display("PASS %0d", row);
        else $display("FAIL %0d", row);
        $finish;
    end
endmodule
