module tb;
    localparam W = 13;
    localparam IDLE = 3'b000, A = 3'b100, B = 3'b010, DENY = 3'b001;
    reg clk = 0, rst, valid, admin;
    reg [1:0] addr;
    reg [W-1:0] data, mask;
    wire grant_a, grant_b, fault;
    wire [W-1:0] value_a, value_b;
    Trial dut(.*);

    integer cycle = 0;
    reg [W-1:0] saved_a, saved_b;

    task automatic sample(input bit after_edge, input [2:0] decision);
        if ({grant_a, grant_b, fault} !== decision)
            $fatal(1, "cycle %0d after=%b grant_a,grant_b,fault expected %b got %b",
                   cycle, after_edge, decision, {grant_a, grant_b, fault});
        if ((cycle != 0 || after_edge) && {value_a, value_b} !== {saved_a, saved_b})
            $fatal(1, "cycle %0d after=%b expected A=%h B=%h got A=%h B=%h",
                   cycle, after_edge, saved_a, saved_b, value_a, value_b);
    endtask

    task automatic step(input bit clear, req, privileged, input [1:0] slot,
                        input [W-1:0] word, bits, input [2:0] decision);
        {rst, valid, admin, addr, data, mask} = {clear, req, privileged, slot, word, bits};
        #1; sample(0, decision);
        clk = 1;
        if (clear) begin
            saved_a = 0;
            saved_b = 0;
        end else begin
            for (integer i = 0; i < W; i++) begin
                if (bits[i] && decision == A) saved_a[i] = word[i];
                if (bits[i] && decision == B) saved_b[i] = word[i];
            end
        end
        #1; sample(1, decision);
        clk = 0; #1;
        cycle++;
    endtask

    initial begin
        // rst, valid, admin, slot, data, mask, decision
        step(1, 1, 1, 0, '1, '1, B);
        step(0, 1, 0, 2, 13'h1acd, '1, A);
        step(0, 1, 1, 0, 13'h04b2, '1, B);
        step(0, 1, 0, 0, '1, 13'h100c, DENY);
        step(0, 1, 1, 0, 13'h1297, 13'h1026, B);
        step(0, 1, 1, 2, '0, 13'h1503, A);
        step(0, 1, 0, 0, '0, '1, DENY);
        step(0, 1, 1, 1, '1, '1, DENY);
        step(0, 1, 1, 3, '1, '1, DENY);
        step(0, 1, 1, 0, '0, '0, DENY);
        step(0, 0, 1, 0, '0, '1, IDLE);
        step(1, 1, 0, 0, '1, '1, DENY);
        step(0, 1, 1, 0, '1, 13'h1120, B);
        $display("PASS");
        $finish;
    end
endmodule
