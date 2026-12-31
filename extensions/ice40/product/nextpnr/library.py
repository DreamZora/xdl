"""Extract the pinned UP5K multiplication modes, never execute the database."""
from decimal import Decimal
from hashlib import sha256
from math import ceil
from pathlib import Path
import re

from xumi_tools.coverage import require

NEXT = "9715a1d56580d0652b4a90d58eb4096ba537e3ce"
ICE = "3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7"
PARAMS = "7f58008a3ebf9bdc0f872a820596764442f329d0c1011108db79353bf6da120f"
TIMING = "eb8abb3dead9c1d4f2a02dcd395cee7e5a99ad607685007317b540928916e848"
CHIP = "ef3d16940fad12cb3eb5104adf2fde4d2a3e43039b954e300689dfad9c2146f2"
INPUTS = [f"{p}[{n}]" for p in "AB" for n in range(16)]
OUTPUTS = [f"O[{n}]" for n in range(32)]
# LSB-first, from icefuzz/make_dsp.py's mapping of the 25-bit configuration.
FIELDS = ("C_REG A_REG B_REG D_REG TOP_8x8_MULT_REG BOT_8x8_MULT_REG "
          "PIPELINE_16x16_MULT_REG1 PIPELINE_16x16_MULT_REG2 TOPOUTPUT_SELECT "
          "TOPADDSUB_LOWERINPUT TOPADDSUB_UPPERINPUT TOPADDSUB_CARRYSELECT "
          "BOTOUTPUT_SELECT BOTADDSUB_LOWERINPUT BOTADDSUB_UPPERINPUT "
          "BOTADDSUB_CARRYSELECT MODE_8x8 A_SIGNED B_SIGNED").split()


def width(pin):
    return 2 if pin.endswith(("SELECT", "LOWERINPUT")) else 1


def pinned(path, expected):
    data = Path(path).read_bytes()
    require(sha256(data).hexdigest() == expected, f"unexpected database {path}")
    return data


def parameters(key):
    result = {"NEG_TRIGGER": 0}
    for field in FIELDS:
        size = width(field)
        result[field] = key & ((1 << size)-1)
        key >>= size
    require(key == 0, "invalid mode key")
    return result


def slow(value):
    lo, typ, hi = (Decimal(x) for x in value.split(":"))
    require(all(x.is_finite() for x in (lo, typ, hi)), "unknown timing")
    return hi


def extract(name, rows):
    comb = name.endswith("_BYPASS") and "_IM_" not in name
    data = {}
    for line in rows:
        kind, a, b, *values = line.split()
        if kind == "IOPATH" and a in INPUTS and b in OUTPUTS:
            require(comb and len(values) == 2, "unexpected data arc")
            key = (a, b)
        elif kind == "IOPATH" and a == "posedge:CLK" and b in OUTPUTS:
            require(not comb and len(values) == 2, "unexpected launch")
            key = ("CLK", b)
        elif kind in ("SETUP", "HOLD") and a.partition(":")[2] in INPUTS:
            require(not comb and b == "posedge:CLK" and len(values) == 1, "unexpected capture")
            key = (a, kind)
        else:
            continue
        require(key not in data, f"ambiguous timing {key}")
        data[key] = max(map(slow, values))
    if comb:
        half = "_8X8_" in name
        expected = {(src, dst) for i, src in enumerate(INPUTS) for j, dst in enumerate(OUTPUTS)
                    if (i % 16 // 8 == j // 16 and i % 8 <= j % 16 if half else i % 16 <= j)}
        require(expected <= data.keys() and len(data) == (408 if half else 792), "missing data arcs")
    else:
        require(set(data) == {("CLK", o) for o in OUTPUTS} |
                {(edge+":"+i, k) for edge in ("posedge", "negedge") for i in INPUTS
                 for k in ("SETUP", "HOLD")}, "missing clock arcs")
    return data


def read(ice):
    source = pinned(ice/"icefuzz/make_dsp.py", PARAMS).decode()
    codes = {name: int(key, 2) for key, name in
             re.findall(r'"([01]{25})", "(SB_MAC16_MUL_[SU]_\w+)"', source)}
    require(len(codes) == len(set(codes.values())) == 10, "unexpected DSP mode list")
    library = {}
    for section in pinned(ice/"icefuzz/timings_up5k.txt", TIMING).decode().split("CELL "):
        if not section.startswith("SB_MAC16_MUL_"):
            continue
        name, *rows = section.strip().splitlines()
        require(name in codes and name not in library, "duplicate or unexpected timing cell")
        library[name] = extract(name, rows)
    require(library.keys() == codes.keys(), "missing DSP timing cell")
    return codes, library


def packed(pin):
    return pin.replace("[", "_").rstrip("]")


def worst(data, i, kind):
    return max(data[(edge+":"+i, kind)] for edge in ("posedge", "negedge"))


def emit(ice, path):
    codes, library = read(ice)
    lines = ["// Generated locally from the pinned UP5K database."]
    for ports, group in [(INPUTS, "input"), (OUTPUTS, "output")]:
        lines += [f"static int dsp_{group}(IdString port)", "{", "    switch (port.index) {"]
        lines += [f"        case ID_{packed(s)}: return {i};" for i, s in enumerate(ports)]
        lines += ["        default: return -1;", "    }", "}"]
    lines += ["static unsigned dsp_config(const CellInfo *cell)", "{",
              "    unsigned cfg = 0;", "    auto field = [&](IdString p, int bits) {",
              "        const auto &v = cell->params.at(p);",
              "        if (!v.is_fully_def() || v.size() > 32 || v.as_int64() >= (1 << bits))",
              '            log_error("invalid UP5K DSP parameter\\n");',
              "        cfg = (cfg << bits) | unsigned(v.as_int64());", "    };"]
    for name in ["NEG_TRIGGER", *reversed(FIELDS)]:
        lines.append(f"    field(id_{name}, {width(name)});")
    lines += ["    return cfg;", "}", "static const DspTiming &dsp_model(const CellInfo *cell)", "{",
              "    switch (dsp_config(cell)) {"]
    for name in sorted(codes):
        data = library[name]
        lines.append(f"    case {codes[name]}: {{ // {name}")
        if ("CLK", "O[0]") in data:
            vectors = [[ceil(worst(data, i, k)) for i in INPUTS] for k in ("SETUP", "HOLD")]
            vectors.append([int(data["CLK", o]) for o in OUTPUTS])
            lines.append("        static const DspTiming timings = {true, nullptr,")
            lines.extend("            {"+", ".join(map(str, row))+"}," for row in vectors)
            lines.append("        };")
        else:
            lines.append("        static const int arcs[32][32] = {")
            for i in INPUTS:
                row = [int(data.get((i, o), -1)) for o in OUTPUTS]
                lines.append("            {"+", ".join(map(str, row))+"},")
            lines += ["        };", "        static const DspTiming timings = {false, arcs, {}, {}, {}};"]
        lines += ["        return timings;", "    }"]
    lines += ['    default: log_error("unsupported UP5K DSP mode %u\\n", dsp_config(cell));', "    }", "}"]
    path.write_text("\n".join(lines)+"\n")
