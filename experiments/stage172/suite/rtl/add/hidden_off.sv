module tb;
    reg clk = 0, rst, clear, valid, ready, bad;
    reg [11:0] data;
    wire [12:0] frame, alarm;
    wire taken, pulse;
    Trial dut(.*);

    reg receipt;
    integer i;
    task automatic check(input bit post);
        if ({pulse, alarm} !== 14'd0)
            $fatal(1, "step %0d post=%b disabled monitor drove %b/%h", i, post, pulse, alarm);
        if (frame !== {valid, data} || ((post || i) && taken !== receipt))
            $fatal(1, "step %0d post=%b frame=%h taken=%b expected %h/%b",
                   i, post, frame, taken, {valid, data}, receipt);
    endtask

    initial begin
        for (i = 0; i < 4096; i++) begin
            {rst, clear, valid, ready, bad} = ~i[4:0];
            data = (i * 157) ^ 12'h156;
            #1; check(0);
            clk = 1;
            receipt = !rst && valid && ready;
            #1; check(1);
            clk = 0; #1;
        end
        $display("PASS");
        $finish;
    end
endmodule
