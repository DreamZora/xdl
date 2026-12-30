module tb;
    reg clk = 0, rst, clear, valid, ready, bad;
    reg [66:0] data;
    wire [67:0] frame, alarm;
    wire taken, pulse;
    Trial dut(.*);

    integer cycle = 0;
    reg prev_taken;
    reg [67:0] prev_alarm;

    task automatic check(input bit post);
        if ({frame, pulse} !== {valid, data, valid & ready & bad})
            $fatal(1, "cycle %0d post=%b frame=%h pulse=%b", cycle, post, frame, pulse);
        if ((post || cycle) && {taken, alarm} !== {prev_taken, prev_alarm})
            $fatal(1, "cycle %0d post=%b taken/alarm expected %b/%h got %b/%h",
                   cycle, post, prev_taken, prev_alarm, taken, alarm);
    endtask

    task automatic tick(input [4:0] ctl, input [66:0] d, input [67:0] expected);
        {rst, clear, valid, ready, bad} = ctl;
        data = d;
        #1; check(0);
        clk = 1;
        prev_taken = !rst && valid && ready;
        prev_alarm = expected;
        #1; check(1);
        clk = 0; #1; cycle++;
    endtask

    initial begin
        //   rst clear valid ready bad, data, expected alarm
        tick(5'b11111, '1,                      '0);
        tick(5'b00111, 67'h4_00000000_00000000, 68'hc_00000000_00000000);
        tick(5'b00111, 67'h0_80000000_00000001, 68'hc_00000000_00000000);
        tick(5'b01111, 67'h1_80000000_00000002, 68'h9_80000000_00000002);
        tick(5'b01111, 67'h7_deadbeef_1f7c0800, 68'hf_deadbeef_1f7c0800);
        tick(5'b00011, 67'h0_11111111_11111111, 68'hf_deadbeef_1f7c0800);
        tick(5'b01101, 67'h2_f0123445_cda00001, '0);
        tick(5'b01111, 67'h2_f0123445_cda00001, 68'ha_f0123445_cda00001);
        tick(5'b11111, '1,                      '0);
        tick(5'b00110, '1,                      '0);
        for (int i = 0; i < 67; i++) begin
            tick(5'b01000, '0, '0);
            tick(5'b00111, 67'd1 << i, {1'b1, 67'd1 << i});
            tick(5'b00111, '1, {1'b1, 67'd1 << i});
        end
        $display("PASS");
        $finish;
    end
endmodule
