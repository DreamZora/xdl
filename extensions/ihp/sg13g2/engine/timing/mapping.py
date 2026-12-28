"""Independently derive the required checks from mapped signal connectivity."""

from collections import Counter, defaultdict
import json

from . import REGISTER, identifier, require


def read_design(top):
    return f"read_rtlil design.rtlil\nhierarchy -check -top {identifier(top)}\n"


def script(top):
    # Reimport the selected Liberty as black boxes to obtain real pin directions.
    return read_design(top) + f"""synth -top {top} -flatten -noabc
check -assert
scc -expect 0
dfflibmap -liberty map.lib
abc -exe yosys-abc -liberty map.lib
clean
rename -enumerate -pattern g%
write_verilog -noattr -simple-lhs mapped.v
read_liberty -lib -ignore_miss_func map.lib
hierarchy -check -top {top}
write_json cells.json
"""


def origins(meta, raw, top, registers):
    """Follow Q bits through surviving net aliases, including individual RAM words."""
    by_cell = {cell: [] for cell in registers.values()}
    memories = {}
    for path, name in meta["paths"].items():
        unit = meta["definitions"][name]
        prefix = path.partition(".")[2]
        prefix = prefix+"." if prefix else ""

        def trace(label, declaration, width):
            bits = top["netnames"].get(prefix+label, {}).get("bits", [])
            matches = []
            for index, bit in enumerate(bits):
                if bit in registers and index < width:
                    cell = registers[bit]
                    matches.append(cell)
                    by_cell[cell].append(dict(signal=f"{path}.{label}[{index}]", file=unit["source"],
                                              **declaration["source"]))
            return matches

        for signal, row in unit["signals"].items():
            if row["role"] in ("reg", "read_port"):
                trace(signal, row, row["msb"]+1)
        for label, mem in unit.get("memories", {}).items():
            key = path+"."+label
            require(mem["kind"] == "ram" and mem["image"] is None, "E_UNSUPPORTED", f"{key}: RAM without image only")
            cell = raw[name]["cells"][mem["rtlil"]["name"]]
            params = cell["parameters"]
            width, depth = mem["width"], mem["depth"]
            shape = dict(SIZE=depth, WIDTH=width, RD_PORTS=1, WR_PORTS=1, RD_CLK_ENABLE=0,
                         WR_CLK_ENABLE=1, WR_CLK_POLARITY=1, RD_TRANSPARENCY_MASK=0, RD_COLLISION_X_MASK=0)
            require(cell["type"] == "$mem_v2" and params["MEMID"] == "\\"+label
                    and all(int(params[k], 2) == v for k, v in shape.items())
                    and params["INIT"] == "x"*(width*depth)
                    and cell["connections"]["WR_CLK"] == raw[name]["ports"][unit["domains"][mem["domain"]]["clock"]]["bits"],
                    "E_MEMORY", f"{key}: expected uninitialized rising 1R1W, got {cell['type']}")
            cells = [c for slot in range(depth) for c in trace(f"{label}[{slot}]", mem, width)]
            memories[key] = dict(file=unit["source"], source=mem["source"], width=width, depth=depth,
                                 read=mem["read"]["mode"], latency=mem["read"]["latency"],
                                 masked=mem["write"]["mask"] is not None, read_ports=1, write_ports=1,
                                 distinct_word_registers=len(set(cells)))
    return by_cell, memories


def pairs(starts, ends, drivers):
    """Walk backwards to primary inputs and Q pins. Do not consult the SDC."""
    result = []
    used = set()
    for sink, bit in ends.items():
        visited, sources, pending = set(), set(), [bit]
        while pending:
            net = pending.pop()
            if net in visited or net in ("0", "1"):
                continue
            visited.add(net)
            if net in starts:
                sources.add(starts[net])
            else:
                require(net in drivers, "E_PATH", f"{sink}: undriven or unmodelled net {net}")
                pending.extend(drivers[net])
        require(sources, "E_PATH", f"no timed launch for {sink}")
        used.update(sources)
        result.extend((source, sink) for source in sources)
    missing = sorted(set(starts.values()) - used)
    require(result and not missing, "E_PATH", f"no timed capture for {missing}")
    return sorted(result)


def inspect(work, meta, constraints):
    raw = json.loads((work/"raw.json").read_bytes())["modules"]
    modules = json.loads((work/"cells.json").read_bytes())["modules"]
    top = modules[meta["top"]]
    actual = {k: (v["direction"], len(v["bits"])) for k, v in top["ports"].items()}
    require(actual == constraints.ports, "E_PORT", f"mapped ports differ: {actual}")
    starts, ends, drivers, registers = {}, {}, {}, {}
    for name, port in top["ports"].items():
        if name == constraints.clock:
            continue
        for index, net in enumerate(port["bits"]):
            label = name if len(port["bits"]) == 1 else f"{name}[{index}]"
            if port["direction"] == "input":
                starts[net] = label
            else:
                ends[label] = net
    counts = Counter()
    clock = top["ports"][constraints.clock]["bits"]
    for cell, info in top["cells"].items():
        kind = info["type"]
        if kind == "$scopeinfo":
            continue
        identifier(cell)
        pins, directions = info["connections"], info.get("port_directions", {})
        require(kind in modules and pins.keys() == directions.keys() and all(len(v) == 1 for v in pins.values()),
                "E_MODEL", f"{cell}: unmodelled or non-scalar {kind}")
        counts[kind] += 1
        if kind == REGISTER["cell"]:
            q, = pins[REGISTER["output"]]
            require(type(q) is int and q not in starts and pins[REGISTER["clock"]] == clock
                    and all(pins[k] == [v] for k, v in REGISTER["inactive"].items()),
                    "E_PIN", f"{cell}: aliased, wrong clock or active control: {pins}")
            registers[q] = cell
            starts[q] = cell+"/"+REGISTER["output"]
            ends[cell+"/"+REGISTER["data"]] = pins[REGISTER["data"]][0]
        else:
            outputs = [pins[p][0] for p, d in directions.items() if d == "output"]
            inputs = [pins[p][0] for p, d in directions.items() if d == "input"]
            require(len(outputs) == 1 and len(inputs)+1 == len(pins) and outputs[0] not in drivers,
                    "E_MODEL", f"{cell}: expected a single combinational output on {kind}")
            drivers[outputs[0]] = inputs
    require(registers and not starts.keys() & drivers.keys(), "E_MODEL", "missing or multiply driven state")
    expected = pairs(starts, ends, drivers)
    aliases, memories = origins(meta, raw, top, registers)
    resources = dict(cells=dict(counts), registers=len(registers), aliases=aliases, memories=memories)
    return expected, resources
