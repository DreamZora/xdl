module tb;
    localparam W = 1;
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

    integer seed, vector;
    initial begin
        // Reach each observable state, then try every control and data combination.
        for (seed = 0; seed < 6; seed = seed + 1) begin
            for (vector = 0; vector < 256; vector = vector + 1) begin
                tick(6'b100000, 0, 0, EMPTY, 0);
                case (seed)
                    1: tick(6'b010000, 1, 0, REJECT, 0);
                    2, 3: tick(6'b011000, !seed[0], seed[0], A, seed[0]);
                    4, 5: tick(6'b010100, seed[0], !seed[0], B, seed[0]);
                endcase
                // vector: rst, push, pick_b, admin, take_a, take_b, cmd_a, cmd_b
                if (vector[7])
                    tick(vector[7:2], vector[1], vector[0], EMPTY, 0);
                else if ((status == A && !vector[3]) || (status == B && !vector[2]))
                    tick(vector[7:2], vector[1], vector[0], status, data);
                else if (!vector[6])
                    tick(vector[7:2], vector[1], vector[0], EMPTY, 0);
                else if (vector[5])
                    tick(vector[7:2], vector[1], vector[0], A, vector[0]);
                else if (vector[4])
                    tick(vector[7:2], vector[1], vector[0], B, vector[1]);
                else
                    tick(vector[7:2], vector[1], vector[0], REJECT, 0);
            end
        end
        $display("PASS");
        $finish;
    end
endmodule
