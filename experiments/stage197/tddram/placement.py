"""Occupancy controls for a DRAM and a co-located or adjacent logic cell."""
from pathlib import Path
from .fixtures import ORIGINAL

HERE = Path(__file__).resolve().parent
PLACEMENTS = ("blocked", "neighbor", "edit", "rollback", "auto", "shared", "five", "four")


def combined(case):
    macros = "".join(f"`define D{i} 16'h{word:04X}\n" for i, word in enumerate(ORIGINAL))
    high = "E2D9" if case == "edit" else "62D9"
    rtl = macros + f"`define HIGH 16'h{high}\n" + (HERE/"sample.v").read_text().split("endmodule")[0]
    extra = (HERE/"coexist.v").read_text()
    pins = {"e": 14, "f": 16, "function_q": 32}
    if case == "row0":
        extra = extra.replace("h0962", "h0963")
    if case == "row32":
        extra = extra.replace("h83B2", "h83B3")
    if case in ("tie", "far", "second", "near"):
        extra = extra.replace('.MODE("LOGIC")', '.MODE("LOGIC"), .CLKMUX("0"), .SRMUX("0"), .CEMUX("1")')
        extra = extra.replace(".ce(1'b0), .clk(1'b0), .sr(1'b0)", ".ce(), .clk(), .sr()")
    if case in ("shared", "five", "four"):
        del pins["f"]
        extra = extra.replace("1'b0,f", "1'b0,we" if case == "shared" else "1'b0,1'b0")
    if case in ("five", "four"):
        extra = extra.replace('.LSFXMUX0("FUNC6")', '.LSFXMUX0("LUTG")')
        extra = extra.replace(".f(), .fx(joined)", ".f(joined), .fx()")
    if case == "four":
        del pins["e"]
        extra = extra.replace('.LSFMUX0("FUNC5")', '.LSFMUX0("LUTF")').replace(".e({e,e})", ".e(2'b00)")
    inputs = "".join(f"input {name}, " for name in pins if name != "function_q")
    rtl = rtl.replace("output y,", inputs+"output function_q, y,")+extra
    tile = "x3y54" if case in ("second", "near") else "x1y19"
    loc = "set_inst_assignment {rows_syn_1} {location="+tile+"z0;}\n"
    if case != "auto":
        site = "x2y19z3" if case in ("neighbor", "edit", "rollback", "row0", "row32", "again") else (
            "x1y19z2" if case == "blocked" else "x1y19z3")
        if case in ("far", "second", "near"):
            site = {"far":"x2y19z3", "second":"x3y54z3", "near":"x4y54z3"}[case]
        loc += "set_inst_assignment {logic_cell} {location="+site+";}\n"
    for port, number in pins.items():
        loc += f"set_pin_assignment {{{port}}} {{LOCATION=P{number}; IOSTANDARD=LVCMOS33;}}\n"
    return rtl, loc
