// Digital time only. Drive stable inputs before the rising edge and sample
// after nonblocking updates. No hierarchical reads or counter seeding.
module tb;
    reg bclk = 0, button_n = 1;
    reg uclk = 0, reset_n = 1, rx = 1;
    wire led, tx;
    yadan_blink lamp(.clk(bclk), .key_n(button_n), .led(led));
    yadan_monitor reporter(.clk(uclk), .key_n(reset_n), .rx(rx), .tx(tx));

    task automatic lamp_epoch(input integer cycles);
        integer n;
        reg want;
        begin
            #1 button_n = 0;
            #1 if (led !== 0) $fatal(1, "LED: stopped clock reset, got %b", led);
            bclk = 0;
            #1 button_n = 1;
            for (n = -1; n <= cycles; n = n + 1) begin
                bclk = 0;
                #1 bclk = 1;
                #1 want = n >= 6000000 && n < 12000000;
                if (led !== want)
                    $fatal(1, "LED work edge %0d: expected %b, got %b", n, want, led);
            end
        end
    endtask

    // Decode positions from absolute time and compare each 8N1 symbol in full.
    // The first two edges (-1 and 0) are for reset release only.
    function automatic reg serial_level(input integer n);
        integer packet, symbol;
        reg [7:0] payload;
        begin
            serial_level = 1;
            if (n > 24000) begin
                packet = (n - 1) / 24000;
                symbol = ((n - 1) % 24000) / 625;
                if (symbol < 20) begin
                    payload = symbol < 10 ? packet - 1 : (packet == 2 ? 8'he1 : 0);
                    case (symbol % 10)
                        0: serial_level = 0;
                        9: serial_level = 1;
                        default: serial_level = payload[(symbol % 10) - 1];
                    endcase
                end
            end
        end
    endfunction

    task automatic serial_epoch(input integer cycles);
        integer n;
        reg want;
        begin
            #1 reset_n = 0;
            #1 if (tx !== 1) $fatal(1, "TX: stopped clock reset, got %b", tx);
            uclk = 0;
            #1 reset_n = 1;
            for (n = -1; n <= cycles; n = n + 1) begin
                uclk = 0;
                rx = n != 47998;
                #1 uclk = 1;
                #1 want = serial_level(n);
                if (tx !== want)
                    $fatal(1, "TX work edge %0d: expected %b, got %b", n, want, tx);
            end
        end
    endtask

    initial begin
        serial_epoch(96001);
        serial_epoch(36500);
        $display("PASS UART 00 00 01 E1 02 00 / 00 00");
        lamp_epoch(6000000);
        lamp_epoch(12000000);
        $display("PASS LED 0 1 0");
        $finish;
    end
endmodule
