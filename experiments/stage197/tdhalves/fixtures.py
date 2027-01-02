"""Independent fixed-position CAL and unseen groups, shared by the local controls."""

FIELDS = tuple((z, kind, lane) for z in (0, 1, 2, 3)
               for kind in (("F",) if z < 2 else ("F", "G"))
               for lane in ((1,) if z < 2 else (0, 1)))
TEST = ("x3y54", "x38y4")
CAL = "x1y56"
SAMPLES = dict(first="0962", inverse="F69D", other="A6C5")


def role(z, kind, lane):
    return f"z{z}_{kind}{lane}"


def key(z, kind, lane):
    return f"INIT_LUT{kind if z >= 2 else ''}{lane}"


def outlet(kind):
    return "f" if kind == "F" else "fx"


def design(z, kind, lane, value):
    """Single four-input function; all unused logic inputs are tied low."""
    memory = z < 2
    cell = "EG_PHY_MSLICE" if memory else "EG_PHY_LSLICE"
    params = ['.MODE("LOGIC")']
    if not memory:
        for i in range(2):
            params.extend([f'.LSFMUX{i}("LUTF")', f'.LSFXMUX{i}("LUTG")',
                           f'.DEMUX{i}("D")', f'.CMIMUX{i}("C")'])
    for name in ("F" if memory else "FG"):
        for n in range(2):
            table = value if (name, n) == (kind, lane) else "0000"
            params.append(f".{key(z,name,n)}(16'h{table})")
    pins = []
    for pin in "abcd":
        pair = ["1'b0", "1'b0"]
        pair[1-lane] = pin
        pins.append(f".{pin}({{{pair[0]}, {pair[1]}}})")
    if not memory:
        pins.append(".e(2'b00)")
    pins.extend([".mi(2'b00)", ".ce(1'b0)", ".clk(1'b0)", ".sr(1'b0)", ".fci(1'b0)"])
    for name in ("f", "fx", "q", "fco"):
        signal = "result" if name == outlet(kind) else ""
        pins.append(f".{name}({signal})")
    for name, size in (("mode",1), ("di",2), ("we",1), ("waddr",4), ("wclk",1)):
        signal = f"{size}'b0" if memory else ""
        pins.append(f".dpram_{name}({signal})")
    return ("module truth_probe(input a, b, c, d, output y);\n    wire [1:0] result;\n"
            f"    {cell} #(\n        " + ",\n        ".join(params)
            + "\n    ) element (\n        " + ",\n        ".join(pins)
            + f"\n    );\n    assign y = result[{lane}];\nendmodule\n")


FIVE = dict(first="A6C50962", low="A6C50D62", high="62D90D62", restore="A6C50962")
PAIRS = ((2, 0), (2, 1), (3, 0), (3, 1))


def func5(z, lane, value):
    source = design(z, "F", lane, value[4:])
    other = f".INIT_LUTG{lane}(16'h0000)"
    pair = "e, 1'b0" if lane else "1'b0, e"
    return (source.replace("d, output", "d, e, output")
            .replace(other, f".INIT_LUTG{lane}(16'h{value[:4]})")
            .replace(f'.LSFMUX{lane}("LUTF")', f'.LSFMUX{lane}("FUNC5")')
            .replace(".e(2'b00)", ".e({" + pair + "})"))


def edits(n):
    initial = 0x62D983B2A6C50962 if n == 6 else 0xC2713F65F0A7DC1062D983B2A6C50962
    bits = (0,31,32,63) if n == 6 else (0,31,32,63,64,127)
    return dict(first=initial, **{f"b{i}":initial ^ (1<<i) for i in bits}, restore=initial)
