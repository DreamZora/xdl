"""Recover every data launch and capture independently of the SDC and STA logs."""

from collections import Counter, defaultdict
from graphlib import CycleError, TopologicalSorter

from ..timing.common import identifier, require
from ..timing.mapping import pairs
from ..timing.sg13g2 import REGISTER


# Only combinational cells with characterized scalar pins can extend a data cone.
# In particular, a latch or a clock gate with one output is not combinational here.
GATES = {}
for family, inputs, output in (
        ("a21o_1 a21o_2", "A1 A2 B1", "X"),
        ("a21oi_1 a21oi_2 o21ai_1", "A1 A2 B1", "Y"),
        ("a221oi_1", "A1 A2 B1 B2 C1", "Y"),
        ("a22oi_1", "A1 A2 B1 B2", "Y"),
        ("and2_1 and2_2 or2_1 or2_2 xor2_1", "A B", "X"),
        ("and3_1 and3_2 or3_1 or3_2", "A B C", "X"),
        ("and4_1 and4_2 or4_1 or4_2", "A B C D", "X"),
        ("buf_1 buf_2 buf_4 buf_8 buf_16", "A", "X"),
        ("inv_1 inv_2 inv_4 inv_8 inv_16", "A", "Y"),
        ("mux2_1 mux2_2", "A0 A1 S", "X"),
        ("mux4_1", "A0 A1 A2 A3 S0 S1", "X"),
        ("nand2_1 nand2_2 nor2_1 nor2_2 xnor2_1", "A B", "Y"),
        ("nand2b_1 nand2b_2", "A_N B", "Y"),
        ("nand3_1 nor3_1 nor3_2", "A B C", "Y"),
        ("nand3b_1", "A_N B C", "Y"),
        ("nand4_1 nor4_1 nor4_2", "A B C D", "Y"),
        ("nor2b_1 nor2b_2", "A B_N", "Y")):
    for suffix in family.split():
        GATES["sg13g2_"+suffix] = (inputs.split(), output)


def pin_graph(module, clocks, ports, inactive):
    """Cut precisely at Q, D and top-level data pins. Keep synchronous resets."""
    physical = module["ports"]
    clock_bits, starts, ends, drivers, outputs, registers = {}, {}, {}, {}, {}, {}
    for key, port in physical.items():
        name = identifier(key)
        direction, bits = port["direction"], port["bits"]
        require(direction in ("input", "output") and bits
                and not port.get("upto") and not port.get("offset"), "E_PORT", name)
        if name in clocks:
            require(len(bits) == 1 and type(bits[0]) is int and direction == "input"
                    and bits[0] not in clock_bits, "E_CLOCK", name)
            clock_bits[bits[0]] = name
            continue
        for index, net in enumerate(bits):
            label = name if len(bits) == 1 else f"{name}[{index}]"
            require(label in ports and ports[label]["direction"] == direction
                    and ports[label]["clock"] in clocks, "E_PORT", label)
            if label in inactive:
                continue
            require(type(net) is int, "E_PORT", label)
            if direction == "input":
                require(net not in starts, "E_PIN", label)
                starts[net] = label
            else:
                ends[label] = net
    require(set(clock_bits.values()) == clocks.keys() and set(starts.values()) | ends.keys() == ports.keys() - inactive
            and not starts.keys() & clock_bits.keys(), "E_PORT", "wrong clock or data inventory")
    counts = Counter()
    for cell, info in module["cells"].items():
        kind, pins = info["type"], info["connections"]
        if kind == "$scopeinfo" and not pins:
            continue
        counts[kind] += 1
        identifier(cell)
        dff = kind == REGISTER["cell"]
        require(dff or kind in GATES, "E_MODEL", f"{cell}: unsupported cell {kind}")
        inputs, output = (["CLK", "D", "RESET_B"], "Q") if dff else GATES[kind]
        directions = dict.fromkeys(inputs, "input")
        directions[output] = "output"
        require(pins.keys() == directions.keys() and info.get("port_directions") == directions
                and all(len(v) == 1 for v in pins.values()), "E_PIN", f"{cell}: expected {directions}")
        net = pins[output][0]
        require(type(net) is int and net not in starts and net not in drivers and net not in clock_bits,
                "E_PIN", f"{cell}/{output}: aliased or constant driver")
        if dff:
            bit = pins["CLK"][0]
            require(bit in clock_bits and pins["RESET_B"] == ["1"], "E_PIN", f"{cell}: clock or active RESET_B")
            registers[cell] = clock_bits[bit]
            starts[net] = cell+"/Q"
            ends[cell+"/D"] = pins["D"][0]
        else:
            drivers[net] = [pins[p][0] for p in inputs]
            outputs[net] = info
    require(set(registers.values()) == clocks.keys(), "E_CLOCK", "expected active registers on both clocks")
    # Independently reject feedback even if another source reaches the same sink.
    try:
        TopologicalSorter(drivers).prepare()
    except CycleError as exc:
        raise ValueError("E_PATH: combinational cycle") from exc
    return pairs(starts, ends, drivers), registers, outputs, dict(counts)


def origins(module, meta, graph, registers, ports, removed):
    """Check root control bindings and prove a bijection of logical and physical bits."""
    top = meta["top"]
    units = graph.get("definitions", {top: graph})
    bindings = meta["timing"]["clock_bindings"]
    clocks = {(b["instance"], b["port"]): b["root_port"] for b in bindings}
    require(len(clocks) == len(bindings), "E_CLOCK", "ambiguous control binding")

    def root(path, name):
        while path != top:
            path, _, child = path.rpartition(".")
            instance = units[meta["paths"][path]]["instances"][child]
            name = instance["controls"][name]
        return name

    q = {module["cells"][r]["connections"]["Q"][0]: r for r in registers}
    aliases, resets, state = {}, {}, {}
    for path, key in meta["paths"].items():
        unit = units[key]
        for name, row in unit["signals"].items():
            if row["role"] != "register":
                continue
            label = f"{path}.{name}"
            net = module["netnames"].get(label[len(top)+1:])
            domain = unit["domains"][row["domain"]]
            clock = root(path, domain["clock"])
            require(domain["edge"] == "rising" and (path == top or clocks.get((path, domain["clock"])) == clock),
                    "E_CLOCK", label)
            reset = domain["reset"]
            control = None
            if reset:
                control = root(path, reset["signal"])
                require(reset["mode"] == "sync" and control in ports and ports[control]["reset"]
                        and ports[control]["clock"] == clock, "E_RESET", label)
            require(net and len(net["bits"]) == row["width"], "E_STATE", f"{label}: missing state")
            for i, bit in enumerate(net["bits"]):
                if f"{label}[{i}]" in removed:
                    continue
                cell = q.get(bit)
                require(cell and cell not in aliases, "E_STATE", f"{label}[{i}]: missing or shared Q")
                require(registers[cell] == clock, "E_CLOCK", f"{label}[{i}]: {cell}/CLK expected {clock}")
                aliases[cell] = [dict(signal=f"{label}[{i}]", file=unit["source"], **row["at"])]
                resets[cell] = control
                state[label, i] = cell
    require(registers.keys() == aliases.keys(), "E_STATE", f"unattributed {sorted(registers.keys()-aliases.keys())}")
    return aliases, resets, state


def bind(module, meta, graph, chains, outputs, state, resets):
    """Only an exact source-Q to first-D transfer may receive a crossing waiver."""
    cells = module["cells"]
    units = graph.get("definitions", {meta["top"]: graph})
    sinks, crossings = set(), set()
    for chain in chains:
        path = chain["instance"]
        unit = units[meta["paths"][path]]
        names = chain["signals"]
        regs = [state[f"{path}.{name}", 0] for name in names]
        require(len(set(regs)) == 3, "E_CHAIN", chain["key"])
        for index in (1, 2):
            reg = regs[index]
            signal = ".".join(filter(None, [path.partition(".")[2], names[index]]))
            attributes = module["netnames"][signal]["attributes"]
            require(attributes.get("ASYNC_REG") == "TRUE" and reg not in sinks,
                    "E_MARKER", f"{reg}: shared or missing ASYNC_REG")
            sinks.add(reg)
            data = cells[reg]["connections"]["D"][0]
            source = cells[regs[index-1]]["connections"]["Q"][0]
            reset = resets[reg]
            if reset is None:
                require(data == source, "E_CHAIN", f"{reg}: not a direct transfer")
            else:
                gate = outputs.get(data)
                rst, = module["ports"][reset]["bits"]
                row = unit["signals"][names[index]]
                init = unit["nodes"][row["reset_value"]]
                high = unit["domains"][row["domain"]]["reset"]["active_high"]
                require(gate and init["op"] == "const" and init["value"] == 0,
                        "E_CHAIN", f"{reg}: expected synchronous clear")
                pins = gate["connections"]
                if high:
                    # The pinned SG13G2 nor2b function is !(A + !B_N).
                    valid = (gate["type"] in ("sg13g2_nor2b_1", "sg13g2_nor2b_2")
                             and pins["A"] == [rst] and pins["B_N"] == [source])
                else:
                    valid = (gate["type"] in ("sg13g2_and2_1", "sg13g2_and2_2")
                             and {pins["A"][0], pins["B"][0]} == {rst, source})
                require(valid, "E_CHAIN", f"{reg}: wrong clear gate, reset or predecessor")
        chain["cells"] = regs
        crossings.add((regs[0]+"/Q", regs[1]+"/D"))
    return crossings


def inspect(module, meta, graph, clocks, chains, ports, inactive, removed):
    expected, registers, outputs, cells = pin_graph(module, clocks, ports, inactive)
    aliases, resets, state = origins(module, meta, graph, registers, ports, removed)
    crossings = bind(module, meta, graph, chains, outputs, state, resets)

    def clock(pin):
        return registers[pin.split("/")[0]] if "/" in pin else ports[pin]["clock"]

    actual = {(a, b) for a, b in expected if clock(a) != clock(b)}
    require(actual == crossings, "E_CROSSING", f"unexpected or missing crossings {sorted(actual ^ crossings)}")
    starts, ends = defaultdict(set), defaultdict(set)
    for a, b in expected:
        starts[b].add(a)
        ends[a].add(b)
    for chain in chains:
        _, first, second = chain["cells"]
        require(ends[first+"/Q"] == {second+"/D"}, "E_CHAIN", f"{first}: first stage has extra fanout")
    loads = Counter(resets.values())
    loads.update(item["reset"] for item in removed.values())
    for budget in meta["timing"]["io_budgets"]:
        if budget.get("reset"):
            pin = budget["port"]
            require(loads[pin] == budget["register_bits"], "E_RESET",
                    f"{pin}: expected {budget['register_bits']} logical loads, found {loads[pin]} mapped bits")
    for cell, control in resets.items():
        require(not control or control in starts[cell+"/D"], "E_RESET", f"{cell}: missing {control}")
    return dict(pairs=expected, registers=registers, aliases=aliases, cells=cells, sync_controls=resets)
