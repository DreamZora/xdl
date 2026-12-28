module Probe;
    reg clk, rst_n, sample, raw;
    wire stable;
    integer inputs, count;
    reg [3:0] pins;
    Filter dut(.clk(clk), .rst_n(rst_n), .sample(sample), .raw(raw), .stable(stable));
    initial begin
        clk = 1;
        inputs = $fopen("inputs.bin", "r");
        if (!inputs) $finish;
        count = 0;
        while ($fscanf(inputs, "%b", pins) == 1) begin
            {clk, rst_n, sample, raw} = pins;
            #1;
            count = count + 1;
            $display("%0d %b", count, stable);
        end
        $fclose(inputs);
    end
endmodule
