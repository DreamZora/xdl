`timescale 1ns/1ps
// Literal expectations, independent of the generated RTL and primitive models.
// A final accepted item increments the ledger on the FOLLOWING active edge.
module bench;
    localparam INCREMENT = 1;
    reg clk, rst, valid, ready, last;
    wire pending;
    wire [3:0] count;
    reg [4:0] previous;
    integer cycle, observations, i;

    receipt_meter dut(.clk(clk), .rst(rst), .valid(valid), .ready(ready),
                      .last(last), .pending(pending), .count(count));

    task compare;
        input [4:0] expected;
        begin
            if ({pending, count} !== expected)
                $fatal(1, "cycle=%0d clk=%b want=%b got=%b",
                       cycle, clk, expected, {pending, count});
            observations = observations + 1;
        end
    endtask

    task apply;
        input [3:0] pins;
        input [4:0] expected;
        reg [4:0] observed_bill;
        begin
            cycle = cycle + 1;
            // The literal reference counts publications. The edited design
            // books three units per publication; keep only the low four bits.
            observed_bill[4] = expected[4];
            observed_bill[3:0] = expected[3:0] * INCREMENT;
            {rst, valid, ready, last} = pins;
            #25;
            if (cycle > 1)
                compare(previous);
            #25 clk = 1;
            #25;
            compare(observed_bill);
            previous = observed_bill;
            #25 clk = 0;
        end
    endtask

    initial begin
        clk = 0;
        cycle = 0;
        observations = 0;
        #100;
        apply(4'b1111, 5'h00);
        apply(4'b0110, 5'h00); // accepted, not final
        apply(4'b0101, 5'h00); // valid final item, not accepted
        apply(4'b0111, 5'h10);
        apply(4'b0111, 5'h11);
        apply(4'b0000, 5'h02);
        apply(4'b0011, 5'h02); // idle item, despite ready and last
        for (i = 2; i < 16; i = i + 1)
            apply(4'b0111, 16 + i);
        apply(4'b0101, 5'h00); // previous pulse wraps count
        apply(4'b0101, 5'h00);
        apply(4'b0111, 5'h10);
        apply(4'b0111, 5'h11);
        apply(4'b1111, 5'h00); // reset discards both the old pulse and the offer
        apply(4'b0101, 5'h00);
        apply(4'b0111, 5'h10);
        apply(4'b0110, 5'h01);
        apply(4'b0111, 5'h11);
        repeat (4) apply(4'b0000, 5'h02);
        if (cycle != 34 || observations != 67)
            $fatal(1, "incomplete playback");
        $display("PASS samples=%0d cycles=%0d count=%0d", observations, cycle, count);
        $finish(0);
    end
endmodule
