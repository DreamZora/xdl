module bench;
    reg clk = 0;
    reg rst, valid_in, ready_out;
    reg [15:0] seq_in, addend;
    reg [7:0] a, b;
    wire ready_in, valid_out;
    wire [15:0] seq_out;
    wire [7:0] y;
    FixedPipe dut (.*);

    integer fd, n = 0;
    task observe;
        begin
            #1;
            n = n + 1;
            // An uninitialized synchronous reset target is only checked after its first edge.
            if (n > 1) $display("%0d %h %h %h %h", n, ready_in, valid_out, seq_out, y);
        end
    endtask
    initial begin
        fd = $fopen("stim.txt", "r");
        if (!fd) $fatal(1, "missing pins");
        while ($fscanf(fd, "%h %h %h %h %h %h %h", rst, valid_in, seq_in, a, b, addend, ready_out) == 7) begin
            observe();
            clk = 1;
            observe();
            clk = 0;
        end
        $fclose(fd);
    end
endmodule
