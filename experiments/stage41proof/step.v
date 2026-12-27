// One independent transaction step over the exposed current state of the real netlist.
// The arithmetic selector is cut at its three outputs. Every return payload is possible.
module Step #(parameter L=2)(
    input clk, rst, cancel, offer, ready_out,
    input [15:0] tag_in,
    input [64:0] req,
    input [66:0] payload,
    output [2:0] occupied, queued,
    output [3:0] active,
    output legal, returned, take, enter,
    output front_ok, state_ok, tags_ok, words_ok, ok
);
    wire [16:0] meta0, meta1, meta2, meta3;
    wire [82:0] q0, q1, q2, q3;
    wire [64:0] grant;
    wire [15:0] tag_out;
    wire [2:0] buffered, inflight;
    wire ready_in, present, nonempty, multiple;
    Dispatch dut(
        .clk(clk), .rst(rst), .cancel(cancel), .offer(offer), .ready_out(ready_out),
        .tag_in(tag_in), .req(req), .ready_in(ready_in), .present(present),
        .nonempty(nonempty), .multiple(multiple), .grant(grant), .tag_out(tag_out),
        .buffered(buffered), .inflight(inflight), .active(active),
        .occupied(occupied), .queued(queued),
        .meta0(meta0), .meta1(meta1), .meta2(meta2), .meta3(meta3),
        .q0(q0), .q1(q1), .q2(q2), .q3(q3),
        .core$selected(payload[64:0]), .core$valid(payload[65]), .core$multiple(payload[66])
    );

    // Four bits in the sum prevent any illegal state from wrapping to a legal occupancy.
    wire [3:0] depth = {1'b0, queued} + meta0[16] + meta1[16] + meta2[16]
                        + ((L == 3) && meta3[16]);
    wire [3:0] prefix = {queued >= 4, queued >= 3, queued >= 2, queued >= 1};
    assign legal = depth <= 4 && depth == occupied && prefix == active;

    // Form a list in order of arrival, then consume its head if accepted.
    wire [16:0] last = L == 3 ? meta3 : meta2;
    assign returned = last[16];
    wire [82:0] incoming = {last[15:0], payload};
    reg [414:0] list;
    always @* begin
        case (queued)
            0: list = {332'd0, incoming};
            1: list = {249'd0, incoming, q0};
            2: list = {166'd0, incoming, q1, q0};
            3: list = {83'd0, incoming, q2, q1, q0};
            default: list = {incoming, q3, q2, q1, q0};
        endcase
    end
    wire flush = rst || cancel;
    wire [3:0] available = {1'b0, queued} + returned;
    wire show = !flush && (available != 0);
    assign take = show && ready_out;
    wire allow = !flush && (depth - take < 4);
    assign enter = allow && offer;
    wire [82:0] pins = {tag_out, multiple, nonempty, grant};
    wire visible = (pins == (show ? list[82:0] : 83'd0))
                 && (present == show) && (ready_in == allow)
                 && (inflight == (flush ? 0 : depth))
                 && (buffered == (flush ? 0 : queued));

    reg previous_visible;
    reg [331:0] expected_words;
    reg [67:0] expected_tags;
    reg [3:0] expected_count, expected_occupied;
    always @(posedge clk) begin
        previous_visible <= visible;
        expected_words <= take ? list[414:83] : list[331:0];
        expected_tags <= flush ? 68'd0 : {meta2, meta1, meta0, enter, tag_in};
        expected_count <= flush ? 0 : available - take;
        expected_occupied <= flush ? 0 : depth + enter - take;
    end
    assign front_ok = previous_visible && visible;
    assign state_ok = legal && queued == expected_count && occupied == expected_occupied;
    assign tags_ok = {meta3, meta2, meta1, meta0} == expected_tags;
    // Inactive payloads can hold any value, including a speculative write.
    assign words_ok = (expected_count < 1 || q0 == expected_words[82:0])
                   && (expected_count < 2 || q1 == expected_words[165:83])
                   && (expected_count < 3 || q2 == expected_words[248:166])
                   && (expected_count < 4 || q3 == expected_words[331:249]);
    assign ok = front_ok && state_ok && tags_ok && words_ok;
endmodule
