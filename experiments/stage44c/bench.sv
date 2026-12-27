module tb;
    reg d;
    wire direct, via;
    Top dut(.*);
    initial begin
        d = 0;
        #1;
        if ({direct, via} !== 2'b10) $fatal(1, "incorrect binding at d=0");
        d = 1;
        #1;
        if ({direct, via} !== 2'b01) $fatal(1, "incorrect binding at d=1");
        $display("PASS");
    end
endmodule
