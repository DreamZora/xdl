// One record gives a low setup interval, the two edge flags and both observations.
// Numeric fields are packed in the declaration order of station.sv.
module tb;
    reg clk, sense_clk, rst, sense_rst, req, who, take;
    reg [7:0] addr;
    reg [6:0] tag;
    reg [15:0] temp, volts;
    wire ready, denied, capture, active, tail, pulse;
    wire [1:0] grant, sent;
    wire [7:0] payload, code;
    wire [25:0] actual = {ready, denied, capture, grant, sent, active, tail, payload, pulse, code};
    reg [53:0] pins;
    reg [25:0] expected_low, expected_edge;
    integer file, n, count, tick;
    string path;
    station dut(.*);

    initial begin
        if (!$value$plusargs("vectors=%s", path)) $fatal(1, "supply +vectors=FILE");
        file = $fopen(path, "r");
        if (!file) $fatal(1, "cannot read %s", path);
        if ($fscanf(file, "%d", count) != 1 || count < 1) $fatal(1, "bad length");
        for (n = 0; n < count; n = n + 1) begin
            if ($fscanf(file, "%d %h %h %h", tick, pins, expected_low, expected_edge) != 4)
                $fatal(1, "missing pair %0d", n);
            {clk, sense_clk} = 2'b00;
            {rst, sense_rst, req, who, addr, tag, temp, volts, take} = pins[51:0];
            #1;
            if (n && actual !== expected_low)
                $fatal(1, "event=%0d t=%0d before expected=%h actual=%h",
                       n*2+1, tick, expected_low, actual);
            {clk, sense_clk} = pins[53:52];
            #1;
            if (actual !== expected_edge)
                $fatal(1, "event=%0d t=%0d after expected=%h actual=%h",
                       n*2+2, tick, expected_edge, actual);
        end
        if ($fscanf(file, "%d", tick) == 1) $fatal(1, "extra records");
        $fclose(file);
        $display("PASS %0d", count*2-1);
    end
endmodule
