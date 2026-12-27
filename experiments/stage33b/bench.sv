`timescale 1ns/1ps
module tb;
    reg sys_clk = 0, io_clk = 0, rst_n = 1, wr = 0;
    reg [1:0] sel;
    reg [8:0] data;
    reg ext;
    tri gpio;
    assign gpio = ext;
    wire sampled, tx_ready, uart_tx, done, fault, wd_reset, cause;

`ifdef BITSTREAM
    // Fixed TQ144 socket. The decoded design never reads a PCF.
    Chip chip(
        .pin_21(sys_clk), .pin_93(io_clk), .pin_112(rst_n), .pin_113(wr),
        .pin_128(sel[0]), .pin_129(sel[1]),
        .pin_114(data[0]), .pin_115(data[1]), .pin_116(data[2]), .pin_117(data[3]),
        .pin_118(data[4]), .pin_119(data[5]), .pin_120(data[6]), .pin_121(data[7]),
        .pin_122(data[8]), .pin_87(gpio), .pin_88(sampled), .pin_90(tx_ready),
        .pin_91(uart_tx), .pin_94(done), .pin_95(fault), .pin_96(wd_reset), .pin_97(cause)
    );
`else
    Pins chip(.*);
`endif

    integer file, step;
    task sample(input [7:0] phase);
        $display("%0d %c %b", step, phase,
                 {gpio, sampled, tx_ready, uart_tx, done, fault, wd_reset, cause});
    endtask
    initial begin
        file = $fopen("stimulus.txt", "r");
        if (!file) $fatal(1, "missing stimulus");
        #2 rst_n = 0;
        #8;
        for (step = 0; !$feof(file); step = step + 1) begin
            if ($fscanf(file, "%b %b %b %b %b\n", rst_n, wr, sel, data, ext) != 5)
                $fatal(1, "invalid stimulus");
            #4 sample("P");
            #6 sys_clk = 1;
            #5 sample("S");
            if (step == 12) begin
                #1 ext = 0;
                #1 sample("X");
                #1 ext = 1'bz;
                #1 sample("R");
            end else #4;
            #11 sys_clk = 0;
            io_clk = ~io_clk;
            #5 sample("I");
            #5;
        end
        $display("END %0d", step);
        $fclose(file);
    end
endmodule
