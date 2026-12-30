module tb;
    localparam W = 8;
    reg clk = 0, rst, push, pick_b, admin, take_a, take_b;
    reg [W-1:0] cmd_a, cmd_b;
    wire ready, valid_a, valid_b, denied;
    wire [W-1:0] payload;
    Trial dut(.*);

    localparam EMPTY = 3'b000, A = 3'b100, B = 3'b010, REJECT = 3'b001;
    reg [2:0] status;
    reg [W-1:0] data;
    integer cycle = 0;

    task check(input bit after_edge);
        reg room;
        begin
            case (status)
                A: room = take_a;
                B: room = take_b;
                default: room = 1;
            endcase
            if ({ready, valid_a, valid_b, denied, payload} !== {room, status, data})
                $fatal(1, "cycle %0d after=%b expected ready/status/data %b/%b/%h got %b/%b/%h",
                       cycle, after_edge, room, status, data, ready, {valid_a, valid_b, denied}, payload);
        end
    endtask

    task tick(input [5:0] controls, input [W-1:0] a, b,
              input [2:0] new_status, input [W-1:0] new_data);
        begin
            {rst, push, pick_b, admin, take_a, take_b} = controls;
            cmd_a = a;
            cmd_b = b;
            #1;
            if (cycle > 0) check(0);
            clk = 1;
            #1;
            status = new_status;
            data = new_data;
            check(1);
            clk = 0;
            #1;
            cycle = cycle + 1;
        end
    endtask

    initial begin
        // Controls: reset, push, source B, admin, take A, take B.
        tick(6'b111111, 8'h12, 8'h34, EMPTY, 0);
        tick(6'b010000, 8'h81, 8'h7e, A, 8'h81);
        tick(6'b011101, 8'h02, 8'h50, A, 8'h81);
        tick(6'b011110, 8'h03, 8'h21, B, 8'h21);
        tick(6'b010010, 8'hff, 8'h00, B, 8'h21);
        tick(6'b011001, 8'h11, 8'hcc, REJECT, 0);
        tick(6'b000000, 8'h42, 8'h19, EMPTY, 0);
        tick(6'b011111, 8'hff, 8'h00, B, 0);
        tick(6'b010001, 8'h31, 8'h10, A, 8'h31);
        tick(6'b010010, 8'h19, 8'h55, A, 8'h19);
        tick(6'b000010, 8'h9b, 8'hff, EMPTY, 0);
        tick(6'b011100, 8'hcc, 8'h9b, B, 8'h9b);
        tick(6'b110000, 8'h01, 8'h11, EMPTY, 0);
        $display("PASS");
        $finish;
    end
endmodule
