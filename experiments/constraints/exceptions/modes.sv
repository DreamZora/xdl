// External contracts. The unconstrained streaming mode has no waiver.
module modes;
    reg clk = 0;
    reg [3:0] lhs, rhs;
    wire [4:0] sum;
    integer i, slot, requests = 0;
    PipeAdd dut (clk, lhs, rhs, sum);
    task tick;
        begin
            #1 clk = 1;
            #1 clk = 0;
        end
    endtask
    initial begin
        // One fill cycle plus 128 observed outputs. Only even lhs is legal.
        for (i = 0; i <= 128; i = i + 1) begin
            lhs = i / 16 * 2;
            rhs = i % 16;
            if ($test$plusargs("moving") && i == 2) lhs[0] = 1;
            if (lhs[0] !== 0) $fatal(1, "MOVED_STATIC i=%0d", i);
            tick();
            if (i && sum !== ((i-1)/16 * 2 + (i-1)%16)) $fatal(1, "static sum");
        end
        $display("STATIC 128");
        // Launch at edge 3*i. Observe at edge 3*i+3, concurrently with
        // launching the next pair. No mid-window output is consumed.
        for (i = 0; i <= 256; i = i + 1) begin
            for (slot = 0; slot < 3; slot = slot + 1) begin
                {lhs,rhs} = i[7:0];
                if ($test$plusargs("unstable") && i == 7 && slot == 1) lhs[0] = !lhs[0];
                if ({lhs,rhs} !== i[7:0]) $fatal(1, "UNSTABLE i=%0d slot=%0d", i, slot);
                tick();
                if (slot == 0 && i > 0) begin
                    if (sum !== ((i-1)/16 + (i-1)%16)) $fatal(1, "multicycle sum");
                    requests = requests + 1;
                end
            end
        end
        $display("MULTI %0d", requests);
    end
endmodule
