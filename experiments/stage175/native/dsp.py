"""Read the UP5K lookup fixture's MAC16 from an independently unpacked image.

icebox_vlog traces DSP inputs but does not instantiate the multiplier. Its
segment comments identify the actual routed wires, including mult/O_*.
IceStorm's public chipdb supplies pin and option locations, not a placed graph.
"""
from pathlib import Path
import re


def _database(chipdb):
    # All option locations precede the large .net and routing tables. Some
    # options for the MAC at (0,15) are in IPCON, outside the four DSP tiles.
    cells, bits = {}, {}
    with chipdb.open() as db:
        for line in db:
            if line.startswith(".net "):
                break
            if line.startswith(".extra_cell ") and line.endswith(" MAC16\n"):
                _, x, y, z, _ = line.split()
                fields = {}
                for row in db:
                    if not row.strip():
                        break
                    name, col, tile, pin = row.split()
                    fields[name] = (int(col), int(tile), pin)
                cells[int(x), int(y), int(z)] = fields
            match = re.match(r"^\.(dsp[0-3]|ipcon)_tile_bits 54 16$", line)
            if match:
                for row in db:
                    if not row.strip():
                        break
                    name, *positions = row.split()
                    bits[match[1], name] = [tuple(map(int, re.fullmatch(r"B(\d+)\[(\d+)\]", p).groups()))
                                            for p in positions]
    if len(cells) != 8:
        raise ValueError("expected the eight UP5K MAC16 sites")
    return cells, bits


def _segments(verilog):
    # The lookup operands and outputs are internal nets, never direct pads.
    # In non-stripped IceStorm text, each declaration is followed by all
    # the (x, y, segment) triples connected to that Verilog net.
    segments = {}
    blocks = re.finditer(r"^(?:reg|wire) (n\d+)(?: = 0)?;\n((?:// [^\n]+\n)+)", verilog, re.M)
    for block in blocks:
        for x, y, wire in re.findall(r"^// \((\d+), (\d+), '([^']+)'\)$", block[2], re.M):
            key = int(x), int(y), wire
            if key in segments:
                raise ValueError(f"ambiguous IceStorm segment {key}")
            segments[key] = block[1]
    return segments


def _decode(lines, verilog, chipdb):
    cells, bits = _database(chipdb)
    tiles = {}
    for i, line in enumerate(lines):
        match = re.fullmatch(r"\.(dsp[0-3]|ipcon)_tile (\d+) (\d+)", line)
        if match:
            tiles[int(match[2]), int(match[3])] = match[1], i + 1

    def positions(x, y, field):
        tile, offset = tiles[x, y]
        return [(offset + row, col) for row, col in bits[tile, field]]

    def value(x, y, field):
        return "".join(lines[i][col] for i, col in positions(x, y, field))

    segments = _segments(verilog)
    active = []
    for site, fields in cells.items():
        config = {}
        connected = {}
        for key, (x, y, pin) in fields.items():
            if pin.startswith("CBIT_"):
                config[key] = int(value(x, y, "IpConfig." + pin))
            elif (x, y, pin) in segments:
                connected[key] = segments[x, y, pin]
        if connected or any(config.values()):
            active.append((site, config, connected))
    if len(active) != 1:
        raise ValueError(f"expected one used MAC16, found {[item[0] for item in active]}")
    (x, y, z), config, connected = active[0]
    selected = {"BOTOUTPUT_SELECT_0", "BOTOUTPUT_SELECT_1", "TOPOUTPUT_SELECT_0", "TOPOUTPUT_SELECT_1"}
    if len(config) != 25 or not selected <= config.keys():
        raise ValueError("incomplete MAC16 configuration")
    for key, setting in config.items():
        if setting != int(key in selected):
            raise ValueError(f"unsupported MAC16 configuration: {key}={setting}")
    if value(x, y + 2, "NegClk") != "0":
        raise ValueError("unexpected MAC16 clock inversion")

    # IceStorm UltraPlus documentation: all four DSP tiles must pass LUT
    # input 2 through to the output and enable the cascade. Check the 20
    # raw LC bits in column order, including the disabled FF and carry.
    for tile in range(4):
        for lane in range(8):
            mux = f"Cascade.MULT{tile}_LC0{lane}_inmux02_5"
            if (value(x, y + tile, mux) != "1"
                    or value(x, y + tile, f"LC_{lane}") != "11000011001100001100"):
                raise ValueError(f"wrong MAC16 bypass at ({x},{y + tile}) lane {lane}")

    widths = {"A": 8, "B": 8, "O": 16}
    expected = {f"{bus}_{i}" for bus, width in widths.items() for i in range(width)}
    if connected.keys() != expected or len(set(connected.values())) != len(expected):
        raise ValueError(f"missing, extra or shorted MAC16 ports: {connected}")
    nets = {bus: [connected[f"{bus}_{i}"] for i in range(width)] for bus, width in widths.items()}
    fields = cells[x, y, z]
    for bus in ("A", "B"):
        for i in range(16):
            key = f"{bus}_{i}"
            col, row, pin = fields[key]
            lane, slot = re.fullmatch(r"lutff_(\d+)/in_(\d+)", pin).groups()
            trace = f"dsp{row-y}_{col}_{row}_in_{lane}_{slot}"
            if key not in connected and f"assign {trace} =" not in verilog:
                continue
            signal = connected.get(key, "1'b0")
            if f"assign {trace} = {signal};" not in verilog:
                raise ValueError(f"wrong or missing MAC16 input trace: {key}")

    col, row, pin = fields["MODE_8x8"]
    fault, = positions(col, row, "IpConfig." + pin)
    return dict(site=f"X{x}Y{y}/mac{z}", config=config, input_bits=16, output_bits=16,
                nets=nets, bypass_lanes=32, mode="SB_MAC16_MUL_U_16X16_BYPASS"), fault


def restore(asc: Path, verilog: str, chipdb: Path) -> tuple[str, dict]:
    record, _ = _decode(asc.read_text().splitlines(), verilog, chipdb)
    # In the checked mode unconnected multiplier inputs default to zero.
    # Discard only icebox_vlog's temporary tracing equations. Append the
    # model at the very nets recovered from the ASC, in Verilog MSB order.
    a, b, out = (", ".join(reversed(record["nets"][k])) for k in ("A", "B", "O"))
    instance = f"""
wire [15:0] mac_unused;
SB_MAC16 #(.TOPOUTPUT_SELECT(2'b11), .BOTOUTPUT_SELECT(2'b11)) mac16 (
    .A({{8'b0, {a}}}), .B({{8'b0, {b}}}), .O({{mac_unused, {out}}})
);
"""
    if verilog.count("endmodule") != 1:
        raise ValueError("expected a single decoded module")
    verilog = re.sub(r"^/\* DSP\d.*?\*/ assign dsp\w+ = [^;]+;\n", "", verilog, flags=re.M)
    return verilog.replace("endmodule", instance + "endmodule"), record


def reject_fault(asc: Path, verilog: str, chipdb: Path) -> str:
    """Change MODE_8x8 on the active site in a disposable ASC copy."""
    lines = asc.read_text().splitlines()
    expected, (row, col) = _decode(lines, verilog, chipdb)
    original = lines[row]
    lines[row] = lines[row][:col] + "1" + lines[row][col+1:]
    try:
        _decode(lines, verilog, chipdb)
    except ValueError as error:
        if "MODE_8x8=1" not in str(error):
            raise
        lines[row] = original
        recovered, _ = _decode(lines, verilog, chipdb)
        if recovered != expected:
            raise AssertionError("MAC16 mode did not recover") from error
        return str(error)
    raise AssertionError("a changed MAC16 mode passed readback")
