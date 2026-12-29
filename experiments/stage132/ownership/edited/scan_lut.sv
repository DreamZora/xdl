module scan_lut (
    input wire cfg_clk, cfg_rst, program_en, locked, cfg_page,
    input wire [2:0] slot,
    input wire [15:0] correction,
    input wire scan_clk, scan_rst, fetch, reverse, scan_page,
    input wire [2:0] position,
    output reg [15:0] offset
);
    reg [15:0] entries [0:15];
    wire [2:0] scan_slot = reverse ? 3'd7 - position : position;

    always @(posedge cfg_clk)
        if (!cfg_rst && program_en && !locked)
            entries[{cfg_page, slot}] <= correction;

    always @(posedge scan_clk)
        if (scan_rst)
            offset <= 0;
        else if (fetch)
            offset <= entries[{scan_page, scan_slot}];
endmodule
