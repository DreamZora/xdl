module probe;
    reg data = 0, drive = 1;
    reg outside = 1'bz;
    wire pad, readback;
    assign pad = outside;
    SB_IO #(.PIN_TYPE(6'b101001), .PULLUP(1'b0)) dut(
        .PACKAGE_PIN(pad), .D_IN_0(readback), .D_OUT_0(data), .OUTPUT_ENABLE(drive));
    // The same stable data drives independent input-only and output-only pads.
    wire external_pad, sampled, output_pad;
    assign external_pad = data;
    SB_IO #(.PIN_TYPE(6'b000001), .PULLUP(1'b0)) in_dut(
        .PACKAGE_PIN(external_pad), .D_IN_0(sampled));
    SB_IO #(.PIN_TYPE(6'b011001), .PULLUP(1'b0)) out_dut(
        .PACKAGE_PIN(output_pad), .D_OUT_0(data));
    task sample;
        #1 $display("%b", {external_pad, sampled, output_pad, pad, readback});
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
