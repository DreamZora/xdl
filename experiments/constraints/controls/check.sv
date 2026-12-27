// Local functional models for the two mapped cell types. No delay annotation.
module sg13g2_lgcp_1(input CLK, GATE, output GCLK);
    reg open;
    always @* if (!CLK) open <= GATE;
    assign GCLK = CLK & open;
endmodule

module sg13g2_dfrbpq_1(input CLK, D, RESET_B, output reg Q);
    always @(posedge CLK or negedge RESET_B)
        if (!RESET_B) Q <= 0;
        else Q <= D;
endmodule

module test;
    reg c, clear_n, enable;
    reg [1:0] d;
    wire [1:0] q;
    Stage dut(c, clear_n, enable, d, q);
    task sample(input clock, clear, en, input [1:0] data, want);
        begin
            {c, clear_n, enable, d} = {clock, clear, en, data};
            #1;
            if (q !== want) $fatal(1, "sample %0t expected %b, got %b", $time, want, q);
        end
    endtask
    initial begin
        sample(0,0,0,0,0);
        sample(0,1,1,1,0);
        sample(1,1,1,1,1);
        sample(0,1,1,2,1);
        sample(1,1,1,2,2);
        sample(0,1,0,3,2);
        sample(1,1,0,3,2);
        sample(1,0,0,3,0);
        sample(1,1,0,3,0);
        sample(0,1,1,3,0);
        sample(1,1,1,3,3);
        $display("PASS 11");
    end
endmodule
