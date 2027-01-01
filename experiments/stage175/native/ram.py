"""Check RAM clock polarity directly in the independent IceStorm configuration."""
from functools import lru_cache
import re

from .verify import CHIPDB, require


@lru_cache(maxsize=3)
def clock_table(part):
    # The two halves of a RAM have independent inversion controls. Assign
    # them by the tile actually containing each clock, not a device alias.
    db = (CHIPDB / f"chipdb-{part[-2:]}.txt").read_bytes()
    header, _, wires = db.partition(b"\n.net 0\n")
    bits = {}
    for kind, table in re.findall(rb"^\.(ramb|ramt)_tile_bits 42 16\n(.*?)\n\n", header, re.M | re.S):
        (row, column), = re.findall(rb"^NegClk B(\d+)\[(\d+)\]$", table, re.M)
        bits[kind.decode()] = int(row), int(column)
    clocks = {}
    for x, y, name in re.findall(rb"^(\d+) (\d+) ram/(RCLK|WCLK)$", wires, re.M):
        key = int(x), int(y)
        require(key not in clocks, ("ambiguous RAM clock", part, key))
        clocks[key] = name.decode()
    return bits, clocks


def polarities(lines, part, x, y):
    bits, clocks = clock_table(part)
    fields = {}
    for kind, row in (("ramb", y), ("ramt", y + 1)):
        clock = clocks[x, row]
        r, c = bits[kind]
        pos = lines.index(f".{kind}_tile {x} {row}") + 1 + r
        fields[clock] = dict(tile=kind, x=x, y=row, bit=f"B{r}[{c}]",
                             inverted=int(lines[pos][c]), position=(pos, c))
    require(fields["RCLK"]["inverted"] == 0 and fields["WCLK"]["inverted"] == 1,
            "RAM needs rising read and falling write")
    return fields


def write_registers(raw, clk, mask):
    """Every dynamic write pin must have its own actual register on the read clock."""
    drivers = set(re.findall(rf"\*/ always @\(posedge pin_{clk}\) if \(1'b1\) (\w+) <=", raw))
    used = set()
    for pin, count in (("WE", 1), ("WDATA", 16), ("WADDR", 8), ("MASK", 16 if mask else 0)):
        value, = re.findall(rf"^  \.{pin}\(([^)]+)\),", raw, re.M)
        nets = value.strip("{}").split(", ")
        if pin == "WADDR":
            require(nets[:3] == ["1'b0"] * 3, "unexpected 256-word high addresses")
            nets = nets[3:]
        if not count:
            require(len(nets) == 16 and not drivers.intersection(nets), "expected constant mask")
            continue
        require(len(nets) == len(set(nets)) == count and set(nets) <= drivers
                and used.isdisjoint(nets), (pin, "missing write capture DFF", nets))
        used.update(nets)
    return len(used)


def restore(asc, raw, part, x, y, clk, mask):
    fields = polarities(asc.splitlines(), part, x, y)
    for name, field in fields.items():
        wire = f"// ({field['x']}, {field['y']}, 'ram/{name}')"
        require(raw.count(wire) == 1, ("missing RAM clock wire", wire))
        del field["position"]
    model, = re.findall(r"^(SB_RAM40_4K\w*) #\(", raw, re.M)
    source = raw
    # IceStorm 3e2956fe interprets the bottom as WCLK except on 8k.
    # In the 5k chipdb the upper tile actually owns WCLK. Correct only
    # this known translation, preserving every wire, mode and INIT bit.
    if part == "up5k" and model == "SB_RAM40_4KNR" and fields["WCLK"]["tile"] == "ramt":
        for old, new in (("SB_RAM40_4KNR #(", "SB_RAM40_4KNW #("),
                         (f".RCLKN(pin_{clk})", f".RCLK(pin_{clk})"),
                         (f".WCLK(pin_{clk})", f".WCLKN(pin_{clk})")):
            require(source.count(old) == 1, ("unexpected UP5K clock decoding", old))
            source = source.replace(old, new)
    for item in ("SB_RAM40_4KNW #(", f".RCLK(pin_{clk})", f".WCLKN(pin_{clk})",
                 ".READ_MODE(0)", ".WRITE_MODE(0)"):
        require(source.count(item) == 1, ("unexpected recovered RAM mode", item))
    record = dict(clocks=fields, raw_model=model, model="SB_RAM40_4KNW", clock_pad=clk,
                  corrected=source != raw, write_dff=write_registers(raw, clk, mask))
    return source, record


def reject_same_edge(work, part):
    lines = (work / "recovered.asc").read_text().splitlines()
    (x, y), = re.findall(r"^// RAM TILE (\d+) (\d+)$", (work / "raw.v").read_text(), re.M)
    arguments = part, int(x), int(y)
    fields = polarities(lines, *arguments)
    row, col = fields["WCLK"]["position"]
    original = lines[row]
    lines[row] = original[:col] + "0" + original[col+1:]
    try:
        polarities(lines, *arguments)
    except ValueError as error:
        require(str(error) == "RAM needs rising read and falling write", error)
        lines[row] = original
        require(polarities(lines, *arguments) == fields, "RAM edge did not recover")
        return str(error)
    raise AssertionError("accepted a same-edge configuration")
