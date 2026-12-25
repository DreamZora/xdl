module tb;
    reg clk = 0, rst = 1, valid_in = 0, ready_out = 0;
    reg [7:0] data_in = 0;
    wire ready_in, valid_out;
    wire [7:0] data_out;
    `DUT dut(.*);
    integer i, sent = 0, received = 0, stalled = 0, swaps = 0;
    initial begin
        #1; clk = 1; #1; clk = 0; rst = 0;
        for (i = 1; i <= 100; i = i + 1) begin
            valid_in = sent < 32;
            data_in = sent;
            ready_out = i > 10 && i % 5 != 0;
            #1;
            if ((^{ready_in, valid_out}) === 1'bx) $fatal(1, "unknown handshake");
            // Let the faulty wiring progress to its first observable data loss.
            if (i == 5 && !$test$plusargs("ignore_full") && (ready_in || sent != 4))
                $fatal(1, "backpressure failed");
            if (valid_in && !ready_in) stalled = stalled + 1;
            if (valid_in && ready_in && valid_out && ready_out) swaps = swaps + 1;
            if (valid_out && ready_out) begin
                if (data_out !== received[7:0] || received >= sent)
                    $fatal(1, "expected=%0d saw=%0d", received, data_out);
                received = received + 1;
            end
            if (valid_in && ready_in) sent = sent + 1;
            clk = 1; #1; clk = 0;
        end
        if (valid_out !== 0) $fatal(1, "did not drain");
        $display("accepted=%0d delivered=%0d stalled=%0d simultaneous=%0d",
                 sent, received, stalled, swaps);
    end
endmodule
