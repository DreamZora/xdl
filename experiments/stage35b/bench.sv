module bench;
    parameter W = 65;
    parameter L = 2;
    reg clk = 0;
    reg [W-1:0] req;
    wire [W-1:0] selected;
    wire valid, multiple;
    Probe dut(.*);
    integer fd, n = 0, i;
    reg [W-1:0] expected;
    reg nonempty, many;
    reg [W+1:0] pending [1:L];
    task step;
        begin
            #2 clk = 1;
            #1;
            if (n >= L && {selected,valid,multiple} !== pending[L])
                $fatal(1, "vector %0d expected %h got %h", n-L+1, pending[L], {selected,valid,multiple});
            for (i = L; i > 1; i = i-1) pending[i] = pending[i-1];
            pending[1] = {expected, nonempty, many};
            n = n + 1;
            #1 clk = 0;
        end
    endtask
    initial begin
        fd = $fopen("vectors.txt", "r");
        while ($fscanf(fd, "%h %h %d %d", req, expected, nonempty, many) == 4)
            step;
        req = 0;
        repeat(L) step;
        $display("checked %0d", n-L);
    end
endmodule
