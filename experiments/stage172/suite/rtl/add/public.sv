module tb;
    reg clk = 0, rst, clear, valid, ready, bad;
    reg [7:0] data;
    wire [8:0] frame, alarm;
    wire taken, pulse;
    Trial dut(.*);

    integer cycle = 0;
    reg last_taken;
    reg [8:0] last_alarm;

    task automatic check(input bit after_edge);
        if (frame !== {valid, data} || pulse !== (valid & ready & bad))
            $fatal(1, "cycle %0d post=%b frame=%h pulse=%b", cycle, after_edge, frame, pulse);
        if ((cycle || after_edge) && {taken, alarm} !== {last_taken, last_alarm})
            $fatal(1, "cycle %0d post=%b taken/alarm expected %b/%h got %b/%h",
                   cycle, after_edge, last_taken, last_alarm, taken, alarm);
    endtask

    task automatic tick(input bit reset_i, clear_i, v, r, b,
                        input [7:0] payload, input [8:0] expected);
        {rst, clear, valid, ready, bad, data} = {reset_i, clear_i, v, r, b, payload};
        #1; check(0);
        clk = 1;
        last_taken = !rst && v && r;
        last_alarm = expected;
        #1; check(1);
        clk = 0; #1; cycle++;
    endtask

    initial begin
        //   rst clr v  r  bad  data    alarm after the edge
        tick(1,  0,  1, 1, 1,   8'hff,  9'h000);
        tick(0,  0,  0, 1, 1,   8'h42,  9'h000);
        tick(0,  0,  1, 0, 1,   8'ha5,  9'h000);
        tick(0,  0,  1, 1, 1,   8'ha5,  9'h1a5);
        tick(0,  0,  1, 1, 1,   8'h7c,  9'h1a5);
        tick(0,  0,  0, 0, 0,   8'h00,  9'h1a5);
        tick(0,  1,  1, 1, 0,   8'h11,  9'h000);
        tick(0,  0,  1, 1, 0,   8'h62,  9'h000);
        tick(0,  0,  1, 1, 1,   8'h00,  9'h100);
        tick(1,  0,  1, 1, 1,   8'h33,  9'h000);
        $display("PASS");
        $finish;
    end
endmodule
