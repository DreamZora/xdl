// Exercise the actual wrapper, with an external driver and no MCU activity.
module R8Top(input sys_clk, io_clk, rst_n, gpio_i,
             output reg gpio_o, gpio_oe, output uart_tx, done, fault, wd_reset);
    assign {uart_tx, done, fault, wd_reset} = 4'b1000;
endmodule

module probe;
    reg ext, enable;
    wire gpio;
    wire done, fault, uart_tx, wd_reset;
    assign gpio = enable ? ext : 1'bz;
    board dut(.sys_clk(1'b0), .rst_n(1'b0), .*);
    task check(input reg oe, d, drive, data, expected);
        begin
            dut.mcu.gpio_oe = oe;
            dut.mcu.gpio_o = d;
            enable = drive;
            ext = data;
            #1;
            if (gpio !== expected || dut.mcu.gpio_i !== expected)
                $fatal(1, "pad mismatch, expected %b, got %b", expected, gpio);
        end
    endtask
    initial begin
        check(0,0,0,0,1'bz);
        check(0,1,1,0,0);
        check(0,0,1,1,1);
        check(1,1,0,0,1);
        check(1,0,0,0,0);
        check(1,0,1,1,1'bx);
        check(0,0,1,1,1);
        $display("BIDIR 7");
    end
endmodule
