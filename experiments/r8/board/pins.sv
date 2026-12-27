// Simulation only. No model of CLKDIVF timing or phase under alignment.
`timescale 1ns/1ps
module CLKDIVF #(parameter DIV = "2.0") (input CLKI, RST, ALIGNWD, output reg CDIVX = 0);
    always @(posedge CLKI) begin
        if (DIV != "2.0" || RST || ALIGNWD) $fatal(1, "unsupported divider settings");
        CDIVX <= !CDIVX;
    end
endmodule

module tb;
    reg sys_clk = 0, rst_n = 0;
    wire uart_tx, done, fault, wd_reset;
    tri0 gpio;
    board dut(.*);
    integer cycles = 0, watchdog = 0, high = 0, returned = 0;
    reg [7:0] sample;
    reg [23:0] bytes = 0;
    integer n, bitno;
    always #20 sys_clk = !sys_clk;
    always @(negedge sys_clk) if (rst_n) begin
        cycles = cycles + 1;
        if (cycles > 20000 || fault !== 0 || ^{done, gpio, wd_reset, uart_tx} === 1'bx)
            $fatal(1, "timeout, fault or unknown on external pins at %0d", cycles);
        if (wd_reset) watchdog = watchdog + 1;
        if (gpio) high = high + 1;
        if (high && !gpio) returned = 1;
    end
    initial begin
        repeat(8) @(negedge sys_clk);
        #3 rst_n = 1;
        for (n = 0; n < 3; n = n + 1) begin
            @(negedge uart_tx);
            #1000;
            if (uart_tx !== 0) $fatal(1, "start bit");
            for (bitno = 0; bitno < 8; bitno = bitno + 1) begin
                #2000;
                sample[bitno] = uart_tx;
            end
            #2000;
            if (uart_tx !== 1) $fatal(1, "stop bit");
            bytes = {bytes[15:0],sample};
        end
        repeat(550) begin
            @(negedge sys_clk);
            if (uart_tx !== 1) $fatal(1, "unexpected transmission");
        end
        if (bytes !== 24'h52380a || done !== 1 || watchdog != 1 || !returned)
            $fatal(1, "tx=%h done=%b watchdog=%d GPIO=%d",bytes,done,watchdog,high);
        $display("R8 %h %0d %0d %0d",bytes,cycles,watchdog,high);
        $finish;
    end
endmodule
