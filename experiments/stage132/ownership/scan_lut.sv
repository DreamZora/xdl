module scan_lut (
    input wire cfg_clk, cfg_rst, program_en, cfg_page,
    input wire [2:0] slot,
    input wire [7:0] correction,
    input wire scan_clk, scan_rst, fetch, scan_page,
    input wire [2:0] position,
    output reg [7:0] offset
);
    reg [7:0] entries [0:15];

    always @(posedge cfg_clk)
        if (!cfg_rst && program_en)
            entries[{cfg_page, slot}] <= correction;

    always @(posedge scan_clk)
        if (scan_rst)
            offset <= 0;
        else if (fetch)
            offset <= entries[{scan_page, position}];
endmodule
