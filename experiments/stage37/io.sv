module probe;
    reg data = 0, drive = 1;
    reg outside = 1'bz;
    wire pad, readback;
    assign pad = outside;
    SB_IO #(.PIN_TYPE(6'b101001), .PULLUP(1'b0)) dut(
        .PACKAGE_PIN(pad), .D_IN_0(readback), .D_OUT_0(data), .OUTPUT_ENABLE(drive));
    task sample;
        #1 $display("%b", {pad, readback});
    endtask
    initial begin
        sample;
        data = 1; sample;
        data = 0; sample;
        drive = 0; sample;
        outside = 1; sample;
        outside = 0; sample;
        data = 1; drive = 1; sample;
        outside = 1'bz; sample;
        drive = 0; sample;
    end
endmodule
