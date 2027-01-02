"""Fixed EG4 digital pin fixture. The products have all 36 result pins."""
CASES = {
    "uu": ("uu", "none"), "ss": ("ss", "none"),
    "su": ("su", "none"), "us": ("us", "none"),
    "wide": ("wide", "none"), "wide_signed": ("wide_signed", "none"),
    "pair": ("ss", "both"), "first": ("ss", "first"),
    "opposite": ("ss", "opposite"), "restore": ("uu", "none"),
}


def pins(mode):
    pads = [2, 3, 4, 5, 10, 11, 12, 13, 14, 16, 17, 18, 19, 23, 27, 28, 29,
            30, 31, 32, 33, 35, 37, 38, 39, 40, 41, 42, 44, 45, 47, 48, 49, 50, 51,
            52, 54, 55, 57, 59, 60, 61, 62, 63, 64, 66, 68, 69, 70, 71, 72, 74, 75, 76,
            77, 78, 79, 80, 81, 82, 83, 84, 86]
    ports = [f"{name}[{i}]" for name, width in (("x",9), ("y",9), ("b",9), ("q",36))
             for i in range(width)]
    result = dict(zip(ports, pads, strict=True))
    if mode != "none":
        result.update(clk=34, en=87)
    return result


def rtl(signs, mode):
    registered = mode != "none"
    ports = "input clk, en, " if registered else ""
    lines = [f"module truth_probe(input [8:0] x, y, b, {ports}output [35:0] q);"]
    if signs.startswith("wide"):
        lanes = [("wide", 18, "{y,x}", "{b,b}", "q", signs == "wide_signed", False, "1'b1")]
    else:
        lanes = [
            ("left", 9, "x", "b", "q[17:0]", signs[0] == "s", registered, "en"),
            ("right", 9, "y", "b", "q[35:18]", signs[1] == "s", mode in ("both","opposite"),
             "~en" if mode == "opposite" else "en"),
        ]
    for name, width, a, b, q, signed, reg, ce in lanes:
        data = "SIGNED" if signed else "UNSIGNED"
        stage = "ENABLE" if reg else "DISABLE"
        clk = "clk" if reg else "1'b0"
        control = ce if reg else "1'b1"
        lines.append(f"""
    EG_LOGIC_MULT #(
        .INPUT_WIDTH_A({width}), .INPUT_WIDTH_B({width}), .OUTPUT_WIDTH({width*2}),
        .INPUTFORMAT("{data}"), .IMPLEMENT("DSP"),
        .INPUTREGA("DISABLE"), .INPUTREGB("DISABLE"),
        .OUTPUTREG("{stage}"), .SRMODE("SYNC")
    ) {name} (
        .a({a}), .b({b}), .p({q}),
        .clk({clk}), .cea(1'b1), .ceb(1'b1), .cepd({control}),
        .rstan(1'b1), .rstbn(1'b1), .rstpdn(1'b1)
    );""")
    return "\n".join(lines)+"\nendmodule\n"

CASES.update(global_pair=("ss","both"), global_first=("ss","first"),
             global_opposite=("ss","opposite"))
CASES.update({name: (name,"none") for name in ("raw_00","raw_10","raw_01","raw_11",
                                             "full_00","full_10","full_01","full_11","raw_restore")})


def physical(case):
    width = 18 if case.startswith("full") else 9
    sa, sb = case[-2:] if case != "raw_restore" else "00"
    return f"""module truth_probe(input [8:0] x, y, b, output [35:0] q);
    EG_PHY_MULT18 #(
        .INPUTREGA("DISABLE"), .INPUTREGB("DISABLE"), .OUTPUTREG("DISABLE"),
        .MODE("MULT{width}X{width}C"), .SIGNEDAMUX("{sa}"), .SIGNEDBMUX("{sb}")
    ) left_syn_2 (.a({{y,x}}), .b({{b,b}}), .p(q),
        .sourcea(1'b1), .sourceb(1'b1), .acin(18'b0), .bcin(18'b0),
        .signeda(1'b0), .signedb(1'b0), .clk(1'b0),
        .cea(1'b1), .ceb(1'b1), .cepd(1'b1),
        .rstan(1'b1), .rstbn(1'b1), .rstpdn(1'b1), .acout(), .bcout());
endmodule
"""
