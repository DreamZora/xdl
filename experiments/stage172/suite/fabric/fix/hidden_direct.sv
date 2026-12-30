module tb;
    localparam W = 13;
    reg req, bank, admin, peek, has_a, has_b;
    reg [W-1:0] word_a, word_b;
    wire deny, retry, take_a, take_b;
    wire [W-1:0] data;
    Trial dut(.*);

    task automatic check_read(input allowed, present, input [1:0] pop, input [W-1:0] head);
        reg [W+3:0] expected;
        begin
            if (!req) expected = '0;
            else if (!allowed) expected = {4'b1000, {W{1'b0}}};
            else if (!present) expected = {4'b0100, {W{1'b0}}};
            else if (peek) expected = {4'b0000, head};
            else expected = {2'b00, pop, head};
            if ({deny, retry, take_a, take_b, data} !== expected)
                $fatal(1, "req/bank/admin/peek/has_a/has_b=%b A=%h B=%h deny/retry/take_a/take_b/data expected %b got %b",
                       {req, bank, admin, peek, has_a, has_b}, word_a, word_b,
                       expected, {deny, retry, take_a, take_b, data});
        end
    endtask

    integer i, k;
    initial begin
        for (k = 0; k <= 2*W+1; k = k+1) begin
            {word_b, word_a} = k == 2*W+1 ? '1 : (1'b1 << k);
            for (i = 0; i < 64; i = i+1) begin
                {req, bank, admin, peek, has_a, has_b} = i;
                #1;
                if (bank == 0) check_read(1'b1, has_a, 2'b10, word_a);
                else check_read(admin, has_b, 2'b01, word_b);
            end
        end
        $display("PASS");
        $finish;
    end
endmodule
