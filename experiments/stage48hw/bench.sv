module tb;
    reg clk = 0;
    reg level, rst, enable, seed;
    reg [2:0] data_in, data_mask;
    reg [3:0] distance, distance_mask;
    wire [2:0] left, logical_right, signed_right, sign_word, fixed_right;
    wire [5:0] doubled;
    Unknown dut(.*);

    integer fd;
    initial begin
        fd = $fopen("events.hex", "r");
        if (!fd) $fatal(1, "missing stimulus");
        while (!$feof(fd)) begin
            if ($fscanf(fd, "%h %h %h %h %h %h %h %h\n",
                        level, rst, enable, seed, data_in, data_mask, distance, distance_mask) != 8)
                $fatal(1, "malformed event");
            #1 clk = level;
            #1 $display("%b %b %b %b %b %b", left, logical_right, signed_right,
                        doubled, sign_word, fixed_right);
        end
        $fclose(fd);
    end
endmodule
