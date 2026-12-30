module tb;
    reg clk = 0, rst, s_valid, s_dst, s_last, a_ready, b_ready;
    reg [7:0] s_data;
    wire s_ready, a_valid, a_last, b_valid, b_last;
    wire [7:0] a_data, b_data;
    Trial dut(.*);

    integer cycle = 0;
    wire [20:0] pins = {s_ready, a_valid, a_last, a_data, b_valid, b_last, b_data};
    reg [20:0] expected;

    task tick(input reset, valid, dst, last, input [7:0] data, input ar, br,
              input ready, input [9:0] a, b);
        begin
            {rst, s_valid, s_dst, s_last, s_data, a_ready, b_ready} =
                {reset, valid, dst, last, data, ar, br};
            #1;
            if (cycle && pins !== expected)
                $fatal(1, "%0d pre: ready/A/B expected %b %h %h, got %b %h %h",
                       cycle, expected[20], expected[19:10], expected[9:0],
                       s_ready, pins[19:10], pins[9:0]);
            clk = 1;
            #1;
            expected = {ready, a, b};
            if (pins !== expected)
                $fatal(1, "%0d post: ready/A/B expected %b %h %h, got %b %h %h",
                       cycle, ready, a, b, s_ready, pins[19:10], pins[9:0]);
            clk = 0;
            #1;
            cycle = cycle + 1;
        end
    endtask

    initial begin
        // Each expected output is {valid, last, data} after the edge.
        //   rst v d l data   ar br ready    A        B
        tick(1, 1, 0, 1, 8'hff, 1, 1, 1, 10'h000, 10'h000);
        tick(0, 1, 0, 0, 8'h81, 1, 1, 1, 10'h281, 10'h000);
        tick(0, 1, 1, 1, 8'h2e, 0, 1, 0, 10'h281, 10'h000);
        tick(0, 0, 1, 0, 8'h13, 0, 1, 0, 10'h281, 10'h000);
        tick(0, 0, 0, 1, 8'h55, 1, 1, 1, 10'h000, 10'h32e);
        tick(0, 1, 0, 1, 8'hfd, 0, 1, 1, 10'h3fd, 10'h000);
        tick(0, 1, 1, 0, 8'h03, 1, 1, 1, 10'h000, 10'h203);
        tick(0, 1, 1, 1, 8'h00, 1, 0, 0, 10'h000, 10'h203);
        tick(0, 0, 0, 0, 8'h9f, 0, 1, 1, 10'h000, 10'h300);
        tick(0, 0, 0, 1, 8'h80, 0, 1, 1, 10'h000, 10'h000);
        tick(0, 1, 0, 1, 8'h4b, 0, 0, 1, 10'h34b, 10'h000);
        tick(1, 1, 1, 1, 8'hcc, 1, 0, 1, 10'h000, 10'h000);
        $display("PASS");
        $finish;
    end
endmodule
