module Probe;
    reg rst, ce;
    reg [1:0] d;
    wire [1:0] word;
`ifdef TAGGED
    reg clk = 1'b0;
    Tagged dut(.clk(clk), .rst(rst), .ce(ce), .d(d[0]), .tag(d[1]), .q(word[0]), .tag_q(word[1]));
`else
    reg clk = 1'b1;
    Falling dut(.clk(clk), .rst(rst), .d(d), .q(word));
`endif
    integer file, tick;
    reg [4:0] event_bits;
    initial begin
        file = $fopen("inputs.bin", "r");
        if (!file) $fatal(1);
        tick = 0;
        while ($fscanf(file, "%b", event_bits) == 1) begin
            {clk, rst, ce, d} = event_bits;
            #1;
            tick = tick + 1;
            $display("%0d %b", tick, word);
        end
        $fclose(file);
    end
endmodule
