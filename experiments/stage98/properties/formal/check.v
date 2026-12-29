// Independent, two-state specification. Only the SAT copy exposes the priority bit.
module Check(
    input clk, rst, ro, input [1:0] req, input [2:0] a, b,
    output state_equal, pins_equal, exclusive, transition_ok
);
    wire [1:0] grant;
    wire vo, favor_b;
    wire [2:0] dout;
    Merge dut(.clk(clk), .rst(rst), .req(req), .a(a), .b(b), .ro(ro),
              .grant(grant), .vo(vo), .dout(dout), .favor_b(favor_b));

    reg full, second;
    reg [2:0] word;
    reg [1:0] selection;
    always @* begin
        selection = 2'b00;
        if (!full || ro) begin
            case (req)
                2'b01: selection = 2'b01;
                2'b10: selection = 2'b10;
                2'b11: selection = second ? 2'b10 : 2'b01;
            endcase
        end
    end
    always @(posedge clk) begin
        if (rst) begin
            full <= 0;
            second <= 0;
            word <= 0;
        end else if (selection[0]) begin
            full <= 1;
            second <= 1;
            word <= a;
        end else if (selection[1]) begin
            full <= 1;
            second <= 0;
            word <= b;
        end else if (ro) begin
            full <= 0;
        end
    end

    assign state_equal = {favor_b, vo, dout} == {second, full, word};
    assign pins_equal = {grant, vo, dout} == {selection, full, word};

    // Transaction invariants depend on the DUT's pins, not the reference state.
    assign exclusive = grant != 3 && !(|(grant & ~req))
                       && ((|grant) == ((|req) && (!vo || ro)));
    reg [1:0] pending;
    reg [2:0] payload;
    always @(posedge clk) begin
        pending <= rst ? 2'd0 : {1'b0,vo} + grant[0] + grant[1] - (vo && ro);
        payload <= rst ? 3'd0 : grant[0] ? a : grant[1] ? b : dout;
    end
    assign transition_ok = pending == {1'b0,vo} && payload == dout;
endmodule
