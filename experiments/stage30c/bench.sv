module bench;
    parameter W = 65;
    reg clk = 0;
    reg [W-1:0] req;
    wire [W-1:0] selected;
    wire valid, multiple;
    Probe dut(.*);
    integer fd, n = 0;
    reg [W-1:0] word, expected;
    reg nonempty, many;
    reg [W+1:0] pending;
    initial begin
        fd = $fopen("vectors.txt", "r");
        while ($fscanf(fd, "%h %h %d %d", word, expected, nonempty, many) == 4) begin
            req = word;
            #2 clk = 1;
            #1;
            if (n > 0 && {selected,valid,multiple} !== pending)
                $fatal(1, "vector %0d expected %h got %h", n, pending, {selected,valid,multiple});
            pending = {expected,nonempty,many};
            n = n + 1;
            #1 clk = 0;
        end
        #2 clk = 1;
        #1 if ({selected,valid,multiple} !== pending) $fatal(1, "last response");
        $display("checked %0d", n);
    end
endmodule
