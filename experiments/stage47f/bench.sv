module bench;
    reg clk = 0;
    reg rst;
    reg [1:0] advance, valid;
    reg [15:0] words;
    wire [15:0] codes, mirror, saved;
    wire [9:0] preview;
    wire [1:0] ready;
    Twin dut (.*);
    integer file, cycle = 0;

    task sample;
        input phase;
        begin
            #1;
            if (cycle > 1 || phase)
                $display("%0d %b %h %h %h %h %h", cycle, phase, codes, mirror, preview, ready, saved);
        end
    endtask

    initial begin
        file = $fopen("stim.txt", "r");
        if (!file) $fatal(1, "missing inputs");
        while ($fscanf(file, "%h %h %h %h", rst, advance, valid, words) == 4) begin
            cycle = cycle + 1;
            sample(0);
            clk = 1;
            sample(1);
            clk = 0;
        end
        $fclose(file);
    end
endmodule
