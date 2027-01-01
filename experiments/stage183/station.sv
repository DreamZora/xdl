// The receiving site has only two deliveries: dispatch RTL and peak_port IP.
// The auditor consumes the *previous* settlement pulse, even on adjacent batches.
module station(
    input wire belt_clk, gate_clk, belt_rst, gate_rst,
    input wire [1:0] valid, last,
    input wire [3:0] tag_a, tag_b,
    input wire [7:0] mass_a, mass_b, tare_a, tare_b,
    input wire take,
    output wire [1:0] ready, grant,
    output wire active, at_end,
    output wire [3:0] ticket,
    output wire [7:0] amount, peak,
    output wire posted,
    output reg [3:0] count
);
    dispatch decks(
        .belt_clk(belt_clk), .gate_clk(gate_clk), .belt_rst(belt_rst), .gate_rst(gate_rst),
        .valid(valid), .last(last), .tag_a(tag_a), .tag_b(tag_b),
        .mass_a(mass_a), .mass_b(mass_b), .tare_a(tare_a), .tare_b(tare_b),
        .take(take), .ready(ready), .grant(grant), .active(active), .at_end(at_end),
        .ticket(ticket), .amount(amount)
    );
    peak_sink #(.W(8)) report(
        .clk(gate_clk), .rst(gate_rst), .valid(active), .ready(take), .last(at_end),
        .amount(amount), .q(peak), .pulse(posted)
    );
    always @(posedge gate_clk)
        if (gate_rst) count <= 4'd0;
        else if (posted) count <= count + 4'd1;
endmodule
