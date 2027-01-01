module bench;
    reg clk, d;
    wire q;
    capture dut(.clk(clk), .d(d), .q(q));

    task sample;
        input value;
        begin
            d = value;
            #5 clk = 1;
            #1 if (q !== value) $fatal(1, "wrong capture");
            d = !value;
            #4 clk = 0;
            #1 if (q !== value) $fatal(1, "changed between rising edges");
        end
    endtask

    initial begin
        clk = 0;
        sample(0);
        sample(1);
        sample(0);
        $display("PASS 3 captures and 3 holds");
        $finish;
    end
endmodule
