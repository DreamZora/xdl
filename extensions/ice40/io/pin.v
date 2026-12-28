`timescale 1ns/1ps
module io_probe;
    reg data = 0;
    reg clk = 0;
    wire pin, registered, registered_pin;

    // Match a registered output and a portable four-state input separately.
    ICESTORM_LC #(.DFF_ENABLE(1'b1), .LUT_INIT(16'haaaa)) cell0
        (.I0(data), .CLK(clk), .O(registered));
    SB_IO #(.PIN_TYPE(6'b011001)) pad (.PACKAGE_PIN(pin), .D_OUT_0(data));
    SB_IO #(.PIN_TYPE(6'b011001)) q (.PACKAGE_PIN(registered_pin), .D_OUT_0(registered));

    task observe;
        #1 $display("%0d %b %b %b %b", $time, data, pin, registered, registered_pin);
    endtask

    initial begin
        observe();
        #9 clk = 1; observe();
        #9 clk = 0; data = 1; observe();
        #9 clk = 1; observe();
        #9 clk = 0; data = 0; observe();
        #9 clk = 1; observe();
        #9 data = 1'bx; observe();
        #9 data = 1'bz; observe();
    end
endmodule
