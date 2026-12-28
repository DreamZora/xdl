module Probe;
    reg clk = 0, rst = 1;
    reg [1:0] data = 0;
    wire [1:0] q;
    Top dut(.*);
    integer i;
    reg [3:0] levels [0:191];
    initial begin
        $readmemb("levels.bin", levels);
        for (i=0; i<192; i=i+1) begin
            {rst, data} = levels[i][2:0];
            #2 clk = levels[i][3];
            #2 $display("%b", q);
        end
    end
endmodule
