// No input to the design except the seven package pins.
`timescale 1ns/1ps
module tb;
    reg sys_clk = 0, rst_n = 1;
    wire uart_tx, done, fault, wd_reset;
    tri gpio;
    reg pull_en = 0, shorted = 0, ext = 1'bz;
    assign (weak0, weak1) gpio = pull_en ? 1'b0 : 1'bz;
    assign (supply0, supply1) gpio = shorted ? 1'b0 : 1'bz;
    assign gpio = ext;
    board dut(.*);
    integer step;
    always #20 sys_clk = !sys_clk;

    task sample;
        $display("%b", {uart_tx, gpio, wd_reset, done, fault});
    endtask

    task run(input integer halves, input reg stuck_low);
        begin
            // Asynchronous assertion between clocks, including during transmission.
            #5 rst_n = 0;
            pull_en = 0;
            #1 sample;
            ext = 1;
            #1 sample;
            ext = 0;
            #1 sample;
            ext = 1'bz;
            #1 sample;
            shorted = stuck_low;
            pull_en = 1;
            repeat (16) begin
                @(sys_clk);
                #1 sample;
            end
            #4 rst_n = 1;
            for (step=1; step<=halves; step=step+1) begin
                @(sys_clk);
                #1 sample;
                if (!stuck_low && step == 430) begin
                    // Remove the pull, check active drive, contend and recover
                    // before the next rising edge. No internal state is forced.
                    pull_en = 0;
                    #1 sample;
                    ext = 0;
                    #1 sample;
                    ext = 1'bz;
                    #1 sample;
                end else if (!stuck_low && step == 462) begin
                    // High impedance immediately after GPIO release.
                    ext = 1;
                    #1 sample;
                    ext = 1'bz;
                    #1 sample;
                    pull_en = 1;
                    #1 sample;
                end
            end
        end
    endtask
    initial begin
        run(9440, 0);
        run(16000, 0);
        run(16000, 0);
        run(2000, 1);
        $display("PASS");
        $finish(0);
    end
endmodule
