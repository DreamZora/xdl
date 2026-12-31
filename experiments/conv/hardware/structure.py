"""Inspect N3's actual collected queue and instantiated 4x4 array."""
from collections import Counter
import re
from types import SimpleNamespace

from ...stage7a.runner import check_hierarchy, check_ports
from ...stage8a.small import ALLOWED
from ...stage8b.hardware.audit import flops, mapped, shape
from ...tiny_tpu.full.hardware import CHILDREN
from ...tiny_tpu.sync.hardware import structure as array_structure


GRAPH = dict(CHILDREN,
             Conv=dict(queue="TileQueue", core="TinyTpu", back="Writeback",
                       **{f"r{i}": "Accumulate" for i in range(4)}),
             TileQueue={}, Accumulate={}, Writeback={"convert": "Quant"}, Quant={})


def banks(module):
    """One asynchronous read and one rising-edge write on every 2x32 RAM."""
    names = set()
    for name, cell in module["cells"].items():
        if not cell["type"].startswith("$mem"):
            continue
        params = cell["parameters"]
        bank = params["MEMID"].removeprefix("\\")
        if not bank or bank in names or int(params["ABITS"], 2) != 1:
            raise ValueError(f"TileQueue: invalid bank {bank} or address width")
        names.add(bank)
        single = dict(cells={name: cell}, ports=module["ports"])
        if shape(SimpleNamespace(depth=2, width=32), single):
            raise ValueError(f"TileQueue.{bank}: registered read")
        pins = cell["connections"]
        if (pins["RD_EN"] != ["1"] or len(pins["RD_ADDR"]) != 1 or len(pins["WR_ADDR"]) != 1):
            raise ValueError(f"TileQueue.{bank}: unexpected address or read enable")
    if len(names) != 8:
        raise ValueError(f"TileQueue: expected eight RAMs, got {sorted(names)}")
    return sorted(names)


def gate_banks(module):
    """Bind all sixteen physical words to unique, uninitialized data flops."""
    q = []
    for cell in module["cells"].values():
        if cell["type"] == "$_DFFE_PP_":
            pins = cell["connections"]
            if pins["C"] != module["ports"]["clk"]["bits"]:
                raise ValueError("TileQueue: data flop uses wrong clock")
            q.extend(pins["Q"])
    if len(q) != 512 or len(set(q)) != 512 or any(type(bit) is not int for bit in q):
        raise ValueError("TileQueue: expected 512 distinct enabled data flops")
    remaining = set(q)
    names = Counter()
    for name, wire in module["netnames"].items():
        match = re.fullmatch(r"xumi\$(\w+)\$([01])", name)
        if not match:
            continue
        names[match[1]] += 1
        bits = set(wire["bits"])
        if len(bits) != 32 or not bits <= remaining or "init" in wire["attributes"]:
            raise ValueError(f"TileQueue: bad gate-level word {name}")
        remaining -= bits
    if remaining or len(names) != 8 or set(names.values()) != {2}:
        raise ValueError("TileQueue: missing gate-level RAM words")
    return sorted(names)


def slots(module, names, gates):
    """The observed slot index must select the real array data."""
    rd = module["ports"]["rd_slot"]["bits"]
    wr = module["ports"]["wr_slot"]["bits"]
    if len(set(rd + wr)) != 2 or any(type(bit) is not int for bit in rd + wr):
        raise ValueError("TileQueue: aliased or constant slots")
    cells = module["cells"].values()
    if gates:
        # With depth two, each single-bit read selects word 0 or 1 directly.
        reads = set()
        for cell in cells:
            p = cell["connections"]
            if cell["type"] == "$_MUX_" and p["S"] == rd:
                reads.add((p["A"][0], p["B"][0]))
        for name in names:
            a, b = [module["netnames"][f"xumi${name}${i}"]["bits"] for i in range(2)]
            if not all(pair in reads for pair in zip(a, b)):
                raise ValueError(f"TileQueue.{name}: gate read order differs from rd_slot")
        return

    # In RTL the write address is a don't-care when its enable is low.
    # Accept that mux only if it shares its select with the full-word enable.
    mux = {tuple(cell["connections"]["Y"]): cell["connections"]
           for cell in cells if cell["type"] == "$mux"}
    for cell in cells:
        if cell["type"] != "$mem_v2":
            continue
        p = cell["connections"]
        if p["RD_ADDR"] != rd:
            raise ValueError("TileQueue: read address differs from rd_slot")
        if p["WR_ADDR"] != wr:
            address = mux.get(tuple(p["WR_ADDR"]), {})
            enable = mux.get(tuple(p["WR_EN"]), {})
            if (address.get("A") != ["x"] or address.get("B") != wr
                    or enable.get("A") != ["0"]*32 or enable.get("B") != ["1"]*32
                    or address["S"] != enable["S"]):
                raise ValueError("TileQueue: active write address differs from wr_slot")


def connections(module):
    """Follow 16 PE words through all four accumulators to the output buffer."""
    wires = {p: port["bits"] for p, port in module["ports"].items()}
    nodes = {name: module["cells"][name]["connections"] for name in GRAPH["Conv"]}
    for name, pins in nodes.items():
        for control in ("clk", "rst"):
            if pins[control] != wires[control]:
                raise ValueError(f"Conv.{name}: wrong {control} connection")
    for pin in ("rd_slot", "wr_slot", "rd_mask", "wr_mask", "used", "ready_in"):
        if nodes["queue"][pin] != wires[pin]:
            raise ValueError(f"Conv.queue.{pin}: changed queue observer")
    core = nodes["core"]
    queue = nodes["queue"]
    for pin, link in (("start", "launch"), ("a_in", "a_tile"), ("b_in", "b_tile")):
        if core[pin] != queue[link] or queue[link] != wires[link]:
            raise ValueError(f"Conv.core.{pin}: incorrect queue wiring")
    if wires["raw_done"] != core["done"]:
        raise ValueError("Conv: changed completion observer")
    for i in range(4):
        p = nodes[f"r{i}"]
        part = slice(i*128, (i+1)*128)
        if (core["c_buf"][part] != p["row"] or p["update"] != wires["commit"]
                or p["total"] != nodes["back"]["tile"][part]):
            raise ValueError(f"Conv.r{i}: changed result wiring")


def hierarchy(modules, target):
    check_hierarchy(modules, GRAPH, netlist=True)
    array_structure({n: modules[n] for n in CHILDREN}, target)
    connections(modules["Conv"])
    copies = Counter()
    stack = ["Conv"]
    while stack:
        unit = stack.pop()
        copies[unit] += 1
        stack.extend(GRAPH[unit].values())
    return copies


def inventory(modules, ports, target):
    check_ports(modules["Conv"], ports.inputs, ports.outputs)
    copies = hierarchy(modules, target)
    logic = state = 0
    for name, module in modules.items():
        if module.get("memories"):
            raise ValueError(f"{name}: uncollected memory")
        allowed = ALLOWED.get(target, frozenset())
        if name == "TileQueue":
            allowed |= {"$_DFFE_PP_"} if target == "gates" else {"$mem_v2"}
        for cell in module["cells"].values():
            kind = cell["type"]
            if kind in modules:
                continue
            if kind.startswith("$mem") and name != "TileQueue":
                raise ValueError(f"unexpected memory in {name}")
            if target in ALLOWED and kind not in allowed:
                raise ValueError(f"{target} {name}: unexpected cell {kind}")
            if target == "gates" and any(len(pin) != 1 for pin in cell["connections"].values()):
                raise ValueError(f"{name}: multi-bit gate pin")
            logic += copies[name]
        state += copies[name] * flops(module["cells"].values())
    gates = target == "gates"
    names = (gate_banks if gates else banks)(modules["TileQueue"])
    if names != [f"{prefix}{i}" for prefix in ("act", "wt") for i in range(4)]:
        raise ValueError(f"TileQueue: unexpected banks {names}")
    slots(modules["TileQueue"], names, gates)
    return dict(definitions=len(modules), children=sum(copies.values())-1, pes=copies["Pe"],
                banks=names, memory_bits=0 if gates else 512, data_flops=512 if gates else 0,
                primitive_cells=logic, flops=state)


def flattened(modules, ports):
    if set(modules) != {"Conv"}:
        raise ValueError("expected a flat Conv netlist")
    module = modules["Conv"]
    check_ports(module, ports.inputs, ports.outputs)
    cells = {k: c for k, c in module["cells"].items() if c["type"] != "$scopeinfo"}
    return mapped(dict(cells=cells))
