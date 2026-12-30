module tb;
    reg clk = 0, rst, clear, valid, ready, bad;
    reg [0:0] data;
    wire [1:0] frame, alarm;
    wire taken, pulse;
    Trial dut(.*);

    bit initialized, receipt;
    bit [1:0] first_error;
    task automatic check(input bit post);
        if (frame !== {valid, data} || pulse !== (valid && ready && bad))
            $fatal(1, "t=%0t post=%b frame=%b pulse=%b", $time, post, frame, pulse);
        if (initialized && {taken, alarm} !== {receipt, first_error})
            $fatal(1, "t=%0t post=%b taken/alarm expected %b/%b got %b/%b",
                   $time, post, receipt, first_error, taken, alarm);
    endtask

    task automatic tick(input [5:0] stimulus);
        {rst, clear, valid, ready, bad, data} = stimulus;
        #1; check(0);
        clk = 1;
        receipt = !rst && valid && ready;
        if (rst || clear) first_error = 0;
        if (receipt && bad && first_error == 0) first_error = 2 + data;
        initialized = 1;
        #1; check(1);
        clk = 0; #1;
    endtask

    initial begin
        // Every pair of post-reset inputs, including a new reset in the second cycle.
        for (int a = 0; a < 32; a++) begin
            for (int b = 0; b < 64; b++) begin
                tick(6'b100000);
                tick(a);
                tick(b);
            end
        end
        $display("PASS");
        $finish;
    end
endmodule
