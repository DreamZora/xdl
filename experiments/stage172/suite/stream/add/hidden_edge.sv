module tb;
    reg clk = 0, rst, vi, mirror, ra, rb, di;
    wire ri, va, vb, da, db;
    Trial dut(.*);

    integer n = 0, contents, stimulus;
    reg a, b, data_a, data_b, retry;
    function automatic bit ready;
        case ({a, b})
            2'b00: ready = 1;
            2'b01: ready = rb;
            2'b10: ready = ra;
            2'b11: ready = ra && rb;
        endcase
    endfunction

    task check;
        begin
            if ({ri, va, da, vb, db} !== {ready(), a, data_a, b, data_b})
                $fatal(1, "step %0d clk=%b: ri va da vb db expected %b got %b",
                       n, clk, {ready(), a, data_a, b, data_b}, {ri, va, da, vb, db});
        end
    endtask

    task tick(input [5:0] pins);
        begin
            {rst, vi, mirror, di, ra, rb} = pins;
            #1;
            if (n != 0) check();
            retry = !rst && vi && !ready();
            clk = 1; #1;
            if (rst || ra) {a, data_a} = 0;
            if (rst || rb) {b, data_b} = 0;
            if (!rst && vi && !a && !b) begin
                {a, data_a} = {1'b1, di};
                if (mirror) {b, data_b} = {1'b1, di};
            end
            check();
            clk = 0; #1;
            n = n + 1;
        end
    endtask

    initial begin
        // Build every pending set for each data bit, then try every input vector.
        for (contents = 0; contents < 8; contents = contents + 1)
            for (stimulus = 0; stimulus < 64; stimulus = stimulus + 1) begin
                tick(6'b100000);
                tick({3'b011, contents[2], 2'b00});
                tick({4'b0000, contents[1:0]});
                tick(stimulus[5:0]);
                if (retry)
                    tick({stimulus[5:2], 2'b11});
                tick(6'b000011);
            end
        $display("PASS");
        $finish;
    end
endmodule
