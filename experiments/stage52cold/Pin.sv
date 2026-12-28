`timescale 1ns/1ps
module tb;
    reg source = 0;
    wire pin;
    SB_IO #(.PIN_TYPE(6'b011001)) pad (.PACKAGE_PIN(pin), .D_OUT_0(source));

    task sample;
        #1 $display("%0d %b %b %b", $time, source, pad.dout, pin);
    endtask

    initial begin
        sample();
        #9 source = 0; sample();
        #9 source = 1; sample();
        #9 source = 0; sample();
        #9 source = 1'bx; sample();
        #9 source = 1'bz; sample();
        #9 source = 0; sample();
    end
endmodule
