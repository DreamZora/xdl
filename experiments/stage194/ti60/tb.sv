`timescale 1ns/1ps
// Supply observed PLL levels, not a PLL simulation. No internal probes or preload.
module tb;
    reg clk = 0, button_n = 1, pll_locked = 1;
    wire pll_rst_n, led;
    ti60 dut(.*);

    task automatic epoch(input integer count);
        integer edge_no, work;
        reg expected;
        begin
            pll_locked = 1;
            for (edge_no = 1; edge_no <= count + 2; edge_no = edge_no + 1) begin
                clk = 0;
                #20 clk = 1;
                #1 work = edge_no - 2;
                expected = (work >= 6250000 && work < 12500000) || work >= 18750000;
                if (led !== expected || pll_rst_n !== 1)
                    $fatal(1, "edge %0d: want %b got %b, RSTN=%b", edge_no, expected, led, pll_rst_n);
                #19;
            end
            $display("PASS %0d working edges", count);
        end
    endtask

    initial begin
        #1 button_n = 0;
        pll_locked = 0;
        #40 if (led !== 0 || pll_rst_n !== 0) $fatal(1, "cold reset");
        button_n = 1;
        repeat (5) begin
            #20 clk = 1;
            #20 clk = 0;
            if (led !== 0 || pll_rst_n !== 1) $fatal(1, "awaiting lock");
        end
        epoch(6250000);
        // Stopped high, a lock pulse shorter than a clock period.
        pll_locked = 0;
        #2 if (led !== 0 || pll_rst_n !== 1) $fatal(1, "lock loss");
        epoch(18750000);
        // The button alone must reset both paths before LOCKED changes.
        button_n = 0;
        #20 if (led !== 0 || pll_rst_n !== 0) $fatal(1, "button ignored");
        $display("PASS stopped-clock resets");
        $finish;
    end
endmodule
