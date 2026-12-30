module tb;
    reg clk = 0, rst, s_valid, s_dst, s_last, a_ready, b_ready;
    reg [68:0] s_data;
    wire s_ready, a_valid, a_last, b_valid, b_last;
    wire [68:0] a_data, b_data;
    Trial dut(.*);

    // Append each accepted transfer once. A reset discards the unread suffix.
    reg [70:0] logbook [0:515];
    integer rd = 0, wr = 0, cycle, seed = 172;
    reg [95:0] noise;
    reg waiting = 0;

    task check(input post);
        reg [70:0] a, b;
        begin
            a = 0;
            b = 0;
            if (rd != wr) begin
                if (logbook[rd][70])
                    b = {1'b1, logbook[rd][69:0]};
                else
                    a = {1'b1, logbook[rd][69:0]};
            end
            if (s_ready !== (wr - rd < 2))
                $fatal(1, "%0d post=%b: ready %b for occupancy %0d", cycle, post, s_ready, wr - rd);
            if ({a_valid, a_last, a_data} !== a)
                $fatal(1, "%0d post=%b A: expected %h got %h", cycle, post, a, {a_valid, a_last, a_data});
            if ({b_valid, b_last, b_data} !== b)
                $fatal(1, "%0d post=%b B: expected %h got %h", cycle, post, b, {b_valid, b_last, b_data});
        end
    endtask

    initial begin
        for (cycle = 0; cycle < 516; cycle = cycle + 1) begin
            noise[31:0] = $random(seed);
            noise[63:32] = $random(seed);
            noise[95:64] = $random(seed);
            rst = cycle % 53 == 0;
            a_ready = cycle >= 512 || noise[72];
            b_ready = cycle >= 512 || noise[73];
            if (!waiting) begin
                s_valid = cycle < 512 && |noise[75:74];
                {s_dst, s_last, s_data} = noise[70:0];
            end
            #1;
            if (cycle) check(0);
            waiting = !rst && s_valid && (wr - rd == 2);
            if (rst) begin
                rd = wr;
            end else begin
                if (rd < wr && (logbook[rd][70] ? b_ready : a_ready))
                    rd = rd + 1;
                if (s_valid && !waiting) begin
                    logbook[wr] = {s_dst, s_last, s_data};
                    wr = wr + 1;
                end
            end
            clk = 1;
            #1;
            check(1);
            clk = 0;
            #1;
        end
        if (rd != wr) $fatal(1, "%0d undelivered", wr - rd);
        $display("PASS");
        $finish;
    end
endmodule
