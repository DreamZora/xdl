module station(
    input wire clk, sense_clk, rst, sense_rst,
    input wire req, who,
    input wire [7:0] addr,
    input wire [6:0] tag,
    input wire [15:0] temp, volts,
    input wire take,
    output wire ready, denied, capture,
    output wire [1:0] grant, sent,
    output wire active, tail,
    output wire [7:0] payload,
    output wire pulse,
    output wire [7:0] code
);
    sampler probes(
        .clk(clk), .sense_clk(sense_clk), .rst(rst), .sense_rst(sense_rst),
        .req(req), .who(who), .addr(addr), .tag(tag),
        .temp(temp), .volts(volts), .take(take),
        .ready(ready), .denied(denied), .capture(capture),
        .grant(grant), .sent(sent), .active(active), .tail(tail), .payload(payload)
    );
    receiver sink(
        .clk(clk), .rst(rst), .active(active), .take(take), .tail(tail),
        .payload(payload), .pulse(pulse), .code(code)
    );
endmodule
