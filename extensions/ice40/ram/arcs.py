"""Check HX1K 256x16 RAM arcs in nextpnr 0.9 SDF against pinned IceStorm data."""
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import re

DATABASE = "a336e731d8f02d4d34f124b0522c026868e8540038984980a1517f1505ef5a01"
EDGES = ("posedge", "negedge")
CLOCKS = {"RCLK", "WCLK"}
ADDRESS = {f"{side}ADDR_{i}" for side in "RW" for i in range(11)}
UNUSED = {f"{side}ADDR_{i}" for side in "RW" for i in range(8, 11)}
INPUTS = (ADDRESS | {"RE", "RCLKE", "WE", "WCLKE"}
          | {f"{bus}_{i}" for bus in ("WDATA", "MASK") for i in range(16)})
OUTPUTS = {f"RDATA_{i}" for i in range(16)}


def require(ok, reason):
    if not ok:
        raise ValueError(f"E_RAM_ARC: {reason}")


def _pin(name):
    return re.sub(r"\[([0-9]+)\]$", r"_\1", name)


def _triple(value):
    parts = value.split(":")
    require(len(parts) == 3 and all(re.fullmatch(r"\d+(?:\.\d+)?", v) for v in parts)
            and list(map(Decimal, parts)) == sorted(map(Decimal, parts)), f"invalid ps tuple {value}")
    return parts


def _table(text):
    # Preserve database precision and check both transitions before folding.
    sections = text.split("\nCELL SB_RAM40_4K\n")
    require(len(sections) == 2, "missing or duplicate SB_RAM40_4K model")
    records, outputs = {}, {}
    for line in sections[1].partition("\nCELL ")[0].strip().splitlines():
        kind, a, b, *times = line.split()
        if kind == "IOPATH":
            pin = _pin(b)
            require(a == "posedge:RCLK" and pin in OUTPUTS and pin not in outputs
                    and len(times) == 2 and times[0] == times[1], f"invalid library read arc {line}")
            outputs[pin] = dict(clock="RCLK", clk_to_q_ps=_triple(times[0]))
        else:
            edge, _, name = a.partition(":")
            pin = _pin(name)
            clock = "RCLK" if pin.startswith("R") else "WCLK"
            key = (pin, kind, edge)
            require(kind in ("SETUP", "HOLD") and edge in EDGES and pin in INPUTS
                    and b == "posedge:" + clock and len(times) == 1 and key not in records,
                    f"invalid library check {line}")
            records[key] = _triple(times[0])
    require(outputs.keys() == OUTPUTS, "incomplete library read paths")
    inputs = {}
    for pin in sorted(INPUTS):
        item = dict(clock="RCLK" if pin.startswith("R") else "WCLK")
        for kind in ("SETUP", "HOLD"):
            rise, fall = (records.get((pin, kind, edge)) for edge in EDGES)
            require(rise is not None and rise == fall, f"incomplete or asymmetric {kind} for {pin}")
            item[kind.lower() + "_ps"] = rise
        if pin not in UNUSED:
            inputs[pin] = item
    return inputs, outputs


def _physical(module):
    settings = module["settings"]
    require(settings["arch.type"] == "hx1k" and settings["arch.package"] == "tq144",
            "expected HX1K-TQ144")
    cells = module["cells"]
    blocks = [(name, cell) for name, cell in cells.items() if cell["type"] == "ICESTORM_RAM"]
    require(len(blocks) == 1, "expected one routed RAM")
    name, block = blocks[0]
    params = block["parameters"]
    require(params["READ_MODE"] == params["WRITE_MODE"] == "00", "expected 256x16 mode")
    require(params["NEG_CLK_R"] == params["NEG_CLK_W"] == "0", "expected rising RAM clocks")
    directions = dict.fromkeys(INPUTS | CLOCKS, "input") | dict.fromkeys(OUTPUTS, "output")
    pins = block["connections"]
    require(block["port_directions"] == directions and pins.keys() == directions.keys(),
            f"{name}: wrong RAM pin inventory")
    for pin, bits in pins.items():
        require(bits == [] if pin in UNUSED else len(bits) == 1 and type(bits[0]) is int,
                f"{name}/{pin}: expected {'unused' if pin in UNUSED else 'connected scalar'}")
    require(len({pins[p][0] for p in OUTPUTS}) == 16, "shorted read data")
    require(pins["RCLK"] == pins["WCLK"], f"{name}: expected one read/write clock")
    sources = [label for label, cell in cells.items() if cell["type"] == "SB_GB"
               and cell["connections"]["GLOBAL_BUFFER_OUTPUT"] == pins["RCLK"]]
    require(len(sources) == 1, f"{name}: expected a unique global clock driver")
    return name, sources[0]


def sdf_tree(text):
    # Only the nextpnr integer-ps dialect. Keep checks in their original cell
    # and section; a row under another instance cannot fill a missing slot.
    stack = [[]]
    for token in re.findall(r"[()]|[^()\s]+", text):
        if token == "(":
            stack.append([])
        elif token == ")":
            require(len(stack) > 1, "unbalanced SDF")
            node = stack.pop()
            require(node and isinstance(node[0], str), "invalid SDF list")
            stack[-1].append(node)
        else:
            stack[-1].append(token)
    require(len(stack) == 1 and len(stack[0]) == 1 and stack[0][0][:1] == ["DELAYFILE"],
            "expected one SDF delay file")
    body = stack[0][0][1:]
    require([row for row in body if row[0] == "TIMESCALE"] == [["TIMESCALE", "1ps"]],
            "expected 1ps SDF time unit")
    return [row for row in body if row[0] == "CELL"]


def sdf_name(value):
    return re.sub(r"\\([\[\]$])", r"\1", value)


def _check_sdf(sdf, instance, source, inputs, outputs):
    cells = sdf_tree(sdf)
    blocks = [cell for cell in cells if cell[1] == ["CELLTYPE", '"ICESTORM_RAM"']]
    require(len(blocks) == 1, "expected a single SDF RAM")
    block, = blocks
    require(len(block) == 5 and block[2][:1] == ["INSTANCE"] and len(block[2]) == 2
            and sdf_name(block[2][1]) == instance, f"missing SDF for {instance}")
    delay, checks = block[3:]
    require(len(delay) == 2 and delay[0] == "DELAY" and delay[1][0] == "ABSOLUTE"
            and checks[0] == "TIMINGCHECK", "unexpected RAM SDF sections")
    remaining = set(outputs)
    for row in delay[1][1:]:
        require(len(row) == 5 and row[:2] == ["IOPATH", "RCLK"] and row[2] in remaining,
                f"unexpected or duplicate RAM IOPATH {row}")
        pin = row[2]
        remaining.remove(pin)
        # nextpnr's chipdb takes the larger transition maximum, then stores integer ps.
        value = int(Decimal(outputs[pin]["clk_to_q_ps"][2]))
        triple = [f"{value}:{value}:{value}"]
        require(row[3:] == [triple, triple], f"{pin}: wrong clock-to-Q time")
    require(not remaining, f"missing IOPATH {sorted(remaining)}")
    remaining = {(pin, edge) for pin in inputs for edge in EDGES}
    for row in checks[1:]:
        require(len(row) == 5 and row[0] == "SETUPHOLD" and len(row[1]) == 2, f"bad check {row}")
        edge, pin = row[1]
        require((pin, edge) in remaining, f"unexpected or duplicate check {edge} {pin}")
        remaining.remove((pin, edge))
        require(row[2] == ["posedge", inputs[pin]["clock"]], f"wrong capture edge or clock at {pin}")
        # These are nextpnr defaults, never replacements for the device table.
        require(row[3:] == [["100:100:100"], ["0:0:0"]], f"unexpected nextpnr check at {pin}")
    require(not remaining, f"missing SETUPHOLD {sorted(remaining)}")
    top = [cell for cell in cells if cell[1] == ["CELLTYPE", '"top"']]
    require(len(top) == 1 and len(top[0]) == 4 and top[0][2] == ["INSTANCE"]
            and len(top[0][3]) == 2 and top[0][3][0] == "DELAY"
            and top[0][3][1][0] == "ABSOLUTE", "expected top-level SDF wiring")
    sinks = {instance + "/" + pin for pin in CLOCKS}
    clocks = [row for row in top[0][3][1][1:] if row[0] == "INTERCONNECT" and sdf_name(row[2]) in sinks]
    require(len(clocks) == 2 and {sdf_name(row[2]) for row in clocks} == sinks
            and all(sdf_name(row[1]) == source + "/GLOBAL_BUFFER_OUTPUT" for row in clocks),
            f"{instance}: SDF clock driver mismatch")
    return dict(setuphold=len(checks)-1, iopath=len(outputs), default_setup_ps=100, default_hold_ps=0)


def verify(module, sdf, library):
    """Return connected RAM pins and exact model values in ps, no path verdict."""
    raw = Path(library).read_bytes()
    require(sha256(raw).hexdigest() == DATABASE, "unverified IceStorm HX1K timing library")
    inputs, outputs = _table(raw.decode())
    try:
        name, source = _physical(module)
        checks = _check_sdf(sdf, name, source, inputs, outputs)
    except (KeyError, IndexError, TypeError) as error:
        raise ValueError(f"E_RAM_ARC: malformed routed RAM or SDF: {error}") from error
    return dict(instance=name, clock_driver=source, inputs=inputs, outputs=outputs,
                library_sha256=DATABASE, sdf=checks, unused=sorted(UNUSED),
                zero_hold=sorted(pin for pin, row in inputs.items() if row["hold_ps"] == ["0"] * 3))
