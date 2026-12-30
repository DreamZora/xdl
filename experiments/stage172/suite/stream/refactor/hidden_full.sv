module tb;
    reg clk = 0, rst, s_valid, s_dst, s_last, s_data, a_ready, b_ready;
    wire s_ready, a_valid, a_last, a_data, b_valid, b_last, b_data;
    Trial dut(.*);

    integer pattern, cycle = 0;
    reg [2:0] first, second, third;
    wire [6:0] pins = {s_ready, a_valid, a_last, a_data, b_valid, b_last, b_data};
    reg [6:0] expected;

    task tick(input reset, valid, input [2:0] offer, input ar, br,
              input integer count, input [2:0] front);
        begin
            {rst, s_valid, s_dst, s_last, s_data, a_ready, b_ready} =
                {reset, valid, offer, ar, br};
            #1;
            if (cycle && pins !== expected)
                $fatal(1, "pattern %o cycle %0d pre: expected %b got %b",
                       pattern, cycle, expected, pins);
            clk = 1;
            #1;
            expected = {count < 2, 6'b0};
            if (count != 0) begin
                if (front[2])
                    expected[2:0] = {1'b1, front[1:0]};
                else
                    expected[5:3] = {1'b1, front[1:0]};
            end
            if (pins !== expected)
                $fatal(1, "pattern %o cycle %0d post: expected %b got %b",
                       pattern, cycle, expected, pins);
            clk = 0;
            #1;
            cycle = cycle + 1;
        end
    endtask

    initial begin
        // All triples of {destination, last, data}, with a waiting third offer.
        for (pattern = 0; pattern < 512; pattern = pattern + 1) begin
            {first, second, third} = pattern[8:0];
            tick(1, 0, 0,      0,          0,          0, 0);
            tick(0, 1, first,  1,          1,          1, first);
            tick(0, 1, second, first[2],   !first[2],  2, first);
            tick(0, 1, third,  first[2],   !first[2],  2, first);
            tick(0, 1, third,  !first[2],  first[2],   1, second);
            tick(0, 1, third,  !second[2], second[2],  1, third);
            tick(0, 0, ~third, third[2],   !third[2],  1, third);
            tick(0, 0, ~third, 1,          1,          0, 0);
        end
        $display("PASS");
        $finish;
    end
endmodule
