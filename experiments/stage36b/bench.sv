module bench;
    reg clk, rst, show, edit;
    reg [3:0] index, entry;
    reg [11:0] color;
    reg [2:0] channels;
    wire [11:0] preview, rgb;
    wire valid;
    Pixel dut(.*);

    integer fd, level, n;
    initial begin
        fd = $fopen("stimulus.txt", "r");
        if (!fd) $fatal(1, "missing input");
        while (!$feof(fd)) begin
            n = $fscanf(fd, "%d %d %d %d %d %d %d %d\n",
                        level, rst, show, index, edit, entry, color, channels);
            if (n != 8) $fatal(1, "invalid input");
            #1 clk = level;
            #1 $display("%03h %b %03h", preview, valid, rgb);
        end
        $fclose(fd);
    end
endmodule
