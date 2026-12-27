`timescale 1ps/1ps
// Functional laboratory model for an exact, zero-phase clock ratio.
// Three regular reference edges establish lock. The final reference
// launches one complete output train, then a missing edge loses lock.
module LabPll #(parameter integer INPUT_PS = 20000, MULTIPLY = 4)
    (input wire REF, output reg FAST = 0, output reg LOCK = 0);
    localparam integer HALF_PS = INPUT_PS / (2*MULTIPLY);
    time last_ref = 0;
    integer streak = 0;
    integer i;
    initial begin
        if (HALF_PS == 0 || 2*HALF_PS*MULTIPLY != INPUT_PS)
            $fatal(1, "unrepresentable half period");
    end
    always @(posedge REF) begin
        if ($time - last_ref == INPUT_PS)
            streak = streak + 1;
        else
            streak = 1;
        last_ref = $time;
        LOCK = (streak >= 3);
        if (LOCK) begin
            for (i = 0; i < MULTIPLY; i = i + 1) begin
                if (i != 0) #(HALF_PS);
                FAST = 1;
                #(HALF_PS);
                FAST = 0;
            end
        end
    end
    // One ps grace avoids an ordering race with an on-time reference.
    always @(posedge REF) fork
        begin
            #(INPUT_PS+1);
            if ($time - last_ref > INPUT_PS) LOCK = 0;
        end
    join_none
endmodule
