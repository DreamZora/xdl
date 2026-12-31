// Independent arbiter: a binary starting lane and one open-group flag.
// The exposed pins are observers only; they do not replace any DUT driver.
module check #(
    parameter integer N = 5, W = 8,
`ifdef WRITEBACK
    localparam B = W + 2, S = 4 * W
`else
    localparam B = W, S = W
`endif
)(
    input wire clk, rst, take,
    input wire [N-1:0] valid, last,
    input wire [N*B-1:0] words,
    output wire related, correct, tail, final_item, hand_final,
    output wire [N-1:0] expected_grant, grant, hand_grant
);
    localparam INDEX = N == 1 ? 1 : $clog2(N);
    reg [INDEX-1:0] turn, winner;
    reg holding, found;
    reg [S-1:0] history;
    integer offset, lane;

    // Visit in reverse so that the nearest valid source wins. A gap while
    // holding a group is idle even when a different source offers data.
    always @* begin
        winner = turn;
        found = 0;
        for (offset = N-1; offset >= 0; offset = offset - 1) begin
            lane = turn + offset;
            if (lane >= N) lane = lane - N;
            if ((offset == 0 || !holding) && valid[lane]) begin
                winner = lane;
                found = 1;
            end
        end
    end

    assign expected_grant = found ? 1 << winner : 0;
    wire [N-1:0] expected_ready = take ? expected_grant : 0;
    wire [B-1:0] value = found ? words[winner*B +: B] : 0;
    assign tail = found && last[winner];
    wire finish = take && tail;
    always @(posedge clk) begin
        if (rst) begin
            turn <= 0;
            holding <= 0;
        end else if (found) begin
            turn <= finish ? (winner == N-1 ? 0 : winner + 1) : winner;
            holding <= !finish;
        end
    end

`ifdef WRITEBACK
    integer slot;
    always @(posedge clk) begin
        if (rst) history <= 0;
        else if (found && take)
            for (slot = 0; slot < 4; slot = slot + 1)
                if (value[W+:2] == slot) history[slot*W+:W] <= value[W-1:0];
    end
    wire [S-1:0] answer = history;
`else
    wire [W-1:0] sum = history + value;
    wire [S-1:0] answer = tail ? sum : 0;
    always @(posedge clk) begin
        if (rst || finish) history <= 0;
        else if (found && take) history <= sum;
    end
`endif

    wire [N-1:0] cursor, hand_owner, hand_mask;
    wire locked;
    wire [S-1:0] memory, hand_memory;
    wire [N-1:0] ready, hand_ready;
    wire [B-1:0] payload, hand_payload;
    wire [S-1:0] result, hand_result;
    wire active, hand_active;

    candidate dut(
        .clk(clk), .rst(rst), .take(take), .valid(valid), .last(last),
        .ready(ready), .grant(grant), .active(active), .final_item(final_item),
        .seen_cursor(cursor), .seen_lock(locked), .seen_state(memory),
`ifdef WRITEBACK
        .writes(words), .addr(payload[W+:2]), .word(payload[W-1:0]), .storage(result)
`else
        .samples(words), .sample(payload), .frame_sum(result)
`endif
    );
    handwritten hand(
        .clk(clk), .rst(rst), .take(take), .valid(valid), .last(last),
        .ready(hand_ready), .grant(hand_grant), .active(hand_active), .final_item(hand_final),
        .seen_owner(hand_owner), .seen_mask(hand_mask), .seen_state(hand_memory),
`ifdef WRITEBACK
        .writes(words), .addr(hand_payload[W+:2]), .word(hand_payload[W-1:0]), .storage(hand_result)
`else
        .samples(words), .sample(hand_payload), .frame_sum(hand_result)
`endif
    );

    // A nonzero hand owner overrides its old priority mask, which is then
    // replaced on completion. Do not restrict that inactive register.
    wire [N-1:0] head = 1 << turn;
    wire [N-1:0] suffix = (turn == 0) ? 0 : {N{1'b1}} << turn;
    assign related = turn < N && cursor == head && locked == holding
                     && hand_owner == (holding ? head : 0)
                     && (holding || hand_mask == suffix)
                     && memory == history && hand_memory == history;
    assign correct = grant == expected_grant && hand_grant == expected_grant
                     && ready == expected_ready && hand_ready == expected_ready
                     && active == found && hand_active == found
                     && final_item == tail && hand_final == tail
                     && payload == value && hand_payload == value
                     && result == answer && hand_result == answer;
endmodule
