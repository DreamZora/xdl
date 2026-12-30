module tb;
    localparam W = 65;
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

    integer i;
    reg [W-1:0] marker;
    initial begin
        // Crossed: only commands from A need permission, as they go to B.
        tick(6'b100000, '0, '0, EMPTY, 0);
        for (i = 0; i < W; i = i + 1) begin
            marker = 65'd1 << i;
            tick(6'b011000, ~marker, marker, A, marker);
            tick(6'b010001, '1, '0, A, marker);
            tick(6'b010110, marker, ~marker, B, marker);
            tick(6'b011110, '0, '1, B, marker);
            tick(6'b010101, ~marker, marker, B, ~marker);
            tick(6'b011001, marker, ~marker, A, ~marker);
            tick(6'b010010, '1, '0, REJECT, 0);
            tick(6'b010011, marker, ~marker, REJECT, 0);
            tick(6'b010100, ~marker, marker, B, ~marker);
            tick(6'b111100, '0, '1, EMPTY, 0);
        end
        $display("PASS");
        $finish;
    end
endmodule
