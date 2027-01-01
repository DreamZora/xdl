// Each event is a complete pin image. Odd events establish inputs with both
// clocks low. Even events can raise neither, one or both clocks together.
module tb;
    reg belt_clk, gate_clk, belt_rst, gate_rst, take;
    reg [1:0] valid, last;
    reg [3:0] tag_a, tag_b;
    reg [7:0] mass_a, mass_b, tare_a, tare_b;
    wire [1:0] ready, grant;
    wire active, at_end, posted;
    wire [3:0] ticket, count;
    wire [7:0] amount, peak;
    wire [30:0] seen = {ready, grant, active, at_end, ticket, amount, peak, posted, count};
    reg [48:0] pins;
    reg [30:0] expected;
    integer fd, length, n;

`ifdef SORTER
    sorter dut(.*);
`else
    station dut(.*);
`endif
    initial begin
        fd = $fopen("events.vec", "r");
        if (!fd || $fscanf(fd, "%d", length) != 1 || length <= 1) $fatal(1, "bad length");
        for (n = 1; n <= length; n = n+1) begin
            if ($fscanf(fd, "%h %h", pins, expected) != 2) $fatal(1, "short input %0d", n);
            {belt_clk, gate_clk, belt_rst, gate_rst, valid, last,
             tag_a, tag_b, mass_a, mass_b, tare_a, tare_b, take} = pins;
            #1;
            if (n == 1) begin
                // Other outputs depend on the state before its first reset.
                if ({ready,grant} !== 4'b0) $fatal(1, "spurious grant on reset entry");
            end else if (seen !== expected)
                $fatal(1, "event=%0d expected=%h actual=%h amount=%0d", n, expected, seen, amount);
        end
        if ($fscanf(fd, "%h", pins) == 1) $fatal(1, "extra input");
        $fclose(fd);
        if (count !== 6 || posted !== 0 || active !== 0) $fatal(1, "not drained");
        $display("PASS %0d", length);
    end
endmodule
