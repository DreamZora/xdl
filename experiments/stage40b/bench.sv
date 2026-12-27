module bench;
    reg clk = 0;
    reg rst, cancel, offer, ready_out;
    reg [64:0] req;
    reg [15:0] tag_in;
    wire ready_in, present, nonempty, multiple;
    wire [64:0] grant;
    wire [15:0] tag_out;
    wire [2:0] inflight, buffered;
    Dispatch dut(.*);

    integer fd, event_num = 0;
    task observe;
        begin
            #1;
            event_num = event_num + 1;
            $display("%0d %h %h %h %h %h %h %h %h", event_num, ready_in, present, tag_out,
                     grant, nonempty, multiple, inflight, buffered);
        end
    endtask
    initial begin
        fd = $fopen("stim.txt", "r");
        if (!fd) $fatal(1, "missing pins");
        while ($fscanf(fd, "%h %h %h %h %h %h", rst, cancel, offer, req, tag_in, ready_out) == 6) begin
            observe();
            clk = 1;
            observe();
            clk = 0;
        end
        $fclose(fd);
    end
endmodule
