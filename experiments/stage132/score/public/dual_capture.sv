// Default 512-byte capture, read out in little-endian pairs.
module dual_capture(
    input logic wc, wrst, we, input logic [8:0] wa,
    input logic [7:0] wd, mask,
    input logic rc, rrst, re, input logic [7:0] ra,
    output logic [15:0] q
);
    logic [15:0] pairs [0:255];
    wire [15:0] strobe = wa[0] ? {mask, 8'b0} : {8'b0, mask};

    always_ff @(posedge wc)
        if (we && !wrst)
            for (int i = 0; i < 16; i++)
                if (strobe[i])
                    pairs[wa[8:1]][i] <= wd[i % 8];

    always_ff @(posedge rc)
        if (rrst) q <= 0;
        else if (re) q <= pairs[ra];
endmodule
