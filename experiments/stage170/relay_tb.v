// Two reversals restore the byte. Index the stimulus instead of duplicating the circuit.
module tb;
    reg clk, rst;
    reg [7:0] code, previous, expected;
    wire [7:0] echo;
    integer i, errors;
    relay dut(.clk(clk), .rst(rst), .code(code), .echo(echo));
`ifdef XUMI_CHECK
    wire [2:0] check_result;
    XumiCheck_round_trip monitor(.clk(clk), .rst(rst), .code(code), .echo(echo),
                                .xumi_hit(check_result[2]), .xumi_checked(check_result[1]),
                                .xumi_failed(check_result[0]));
`endif
`ifdef SHORT
    localparam COUNT = 2;
`else
    localparam COUNT = 260;
`endif
    initial begin
        clk = 0; errors = 0;
        for (i = 0; i < COUNT; i = i + 1) begin
            rst = (i % 130 == 0);
            code = i * 41 + 17;
            expected = (i % 130 < 2) ? 0 : (i - 1) * 41 + 17;
            #2;
            if (i > 0 && echo !== previous) begin
                $display("MISMATCH %0d before %0d %0d", i + 1, previous, echo);
                errors = errors + 1;
            end
`ifdef XUMI_CHECK
            $display("CHECK %0d %b", i + 1, check_result);
            if (check_result[0] !== 1'b0) errors = errors + 1;
`endif
            clk = 1;
            #2;
            if (echo !== expected) begin
                $display("MISMATCH %0d after %0d %0d", i + 1, expected, echo);
                errors = errors + 1;
            end
            previous = expected;
            clk = 0;
        end
        if (errors == 0) $display("PASS %0d", i);
        else $display("FAIL %0d", i);
        $finish;
    end
endmodule
