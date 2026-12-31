"""Bind source instances to Yosys hierarchy and audit physical storage per bank."""
from collections import Counter
from hashlib import sha256
import json

from ...conv.hardware.structure import connections, slots
from ...r5.hardware.paths import longest
from ...round2.enable.check import logic
from ...stage7a.runner import check_hierarchy, check_ports
from ...stage8a.small import ALLOWED
from ...stage8b.hardware.audit import flops, mapped
from .. import device, firmware, layout, project
from . import TOP

ROOTS = dict(soc="CoreFabric", boot="BootRom", scratch="ScratchRam",
             bridge="AxiApb", uart="ApbUart", device="ConvDevice")
BANKS = {prefix + str(i): (2, 32) for prefix in ("act", "wt") for i in range(4)}
ENGINE = dict(pixels=(48, 32), weights=(34, 32), results=(175, 40))


def storage(ram):
    return dict(BootRom={"cells": (256, 32)}, **{ram: {"cells": (1024, 32)}},
                ConvEngine=ENGINE, TileQueue=BANKS)


def instances(graph, top):
    paths = {}
    todo = [(top, top, ())]
    while todo:
        path, kind, ancestry = todo.pop()
        if kind in ancestry or kind not in graph or path in paths:
            raise ValueError(f"{path}: invalid module graph")
        paths[path] = kind
        todo.extend((f"{path}.{k}", v, (*ancestry, kind)) for k, v in graph[kind].items())
    if set(paths.values()) != graph.keys():
        raise ValueError("unreachable modules")
    return paths


def memory_map(module, entries, readonly, image):
    found = {}
    for cell in module["cells"].values():
        if not cell["type"].startswith("$mem"):
            continue
        p = cell["parameters"]
        key = p["MEMID"].removeprefix("\\")
        if cell["type"] != "$mem_v2" or key in found or key not in entries:
            raise ValueError(f"unexpected or duplicate memory {key}")
        size, width = entries[key]
        expected = dict(SIZE=size, WIDTH=width, ABITS=(size-1).bit_length(), OFFSET=0,
                        RD_PORTS=1, RD_CLK_ENABLE=0, WR_PORTS=int(not readonly))
        if not readonly:
            expected.update(WR_CLK_ENABLE=1, WR_CLK_POLARITY=1)
            if cell["connections"]["WR_CLK"] != module["ports"]["clk"]["bits"]:
                raise ValueError(f"{key}: wrong write clock")
        for k, v in expected.items():
            if int(p[k], 2) != v:
                raise ValueError(f"{key}: expected {k}={v}, got {p[k]}")
        init = "x"*(size*width) if image is None else f"{int.from_bytes(image, 'little'):0{size*width}b}"
        if p["INIT"] != init:
            raise ValueError(f"{key}: wrong initialization")
        found[key] = dict(depth=size, width=width, reads=1, writes=int(not readonly))
    if found.keys() != entries.keys():
        raise ValueError("missing memory banks")
    return found


def gate_map(module, entries, readonly, image):
    # The direct gate backend gives every data bit a distinct enabled DFF,
    # except for ROM where the words are literal vectors.
    remaining = set()
    for cell in module["cells"].values():
        if cell["type"] == "$_DFFE_PP_":
            pins = cell["connections"]
            q, = pins["Q"]
            if type(q) is not int or q in remaining or pins["C"] != module["ports"]["clk"]["bits"]:
                raise ValueError("incorrect or shared storage flop")
            remaining.add(q)
    found = {}
    for key, (size, width) in entries.items():
        for i in range(size):
            net = module["netnames"][f"xumi${key}${i}"]
            bits = net["bits"]
            expected = None
            if image is not None:
                value = int.from_bytes(image[i*4:i*4+4], "little")
                expected = f"{value:032b}"
            if readonly:
                if bits != list(reversed(expected)):
                    raise ValueError(f"{key}[{i}]: changed ROM data")
            else:
                if len(bits) != width or len(set(bits)) != width or not remaining.issuperset(bits):
                    raise ValueError(f"{key}[{i}]: aliased or missing storage")
                remaining.difference_update(bits)
                if net["attributes"].get("init") != expected:
                    raise ValueError(f"{key}[{i}]: different initial contents")
        found[key] = dict(depth=size, width=width, data_flops=0 if readonly else size*width)
    if remaining:
        raise ValueError("extra storage flops")
    return found


def same(left, right, label):
    if left != right:
        raise ValueError(f"{label}: unexpected connection or bit order")


def links(modules):
    top = modules[TOP]
    wires = {name: top["cells"][name]["connections"] for name in ROOTS}
    ports = {name: p["bits"] for name, p in top["ports"].items()}
    for index, unit in enumerate(("boot", "scratch", "bridge", "device")):
        for pin in project.FORWARD | project.REVERSE:
            same(wires[unit][pin], wires["soc"][f"s{index}_{pin}"], f"{unit}.{pin}")
    for unit, probe, width in (("boot", "probe_rom", 8), ("scratch", "probe_ram", 10)):
        same(wires[unit]["scan"], ports["scan"], unit)
        same(wires[unit]["scan_addr"], ports["scan_addr"][:width], unit)
        same(wires[unit]["probe"], ports[probe], unit)
    uart_links(top, wires["bridge"], wires["uart"], ports)
    for pin in device.DEBUG:
        same(wires["device"][pin], ports[pin], pin)
    for pin in project.TRACE.keys() | {n for n in ports if n.startswith(("m0_", "s3_"))}:
        same(wires["soc"][pin], ports[pin], pin)
    same(modules["CoreAxi"]["cells"]["cpu"]["type"], "Core32", "CPU")
    connections(modules["ReConv"])


def uart_links(top, bridge, uart, ports):
    for pin in project.APB | project.REPLY:
        if pin != "paddr":
            same(bridge[pin], uart[pin], f"UART.{pin}")
    masked = {}
    for cell in top["cells"].values():
        if cell["type"] in ("$and", "$_AND_"):
            p = cell["connections"]
            masked.update(zip(p["Y"], zip(p["A"], p["B"], strict=True), strict=True))
    for i, (src, dst) in enumerate(zip(bridge["paddr"], uart["paddr"], strict=True)):
        if dst != (src if i < 4 else "0"):
            same(masked.get(dst), (src, str(int(i < 4))), f"UART.paddr[{i}]")
    same(uart["rx"], ["1"], "UART.rx")
    same(uart["tx"], ports["tx"], "UART.tx")


def raw_graph(modules, target, ports, graph, ram, rom_image, ram_image):
    top = ports.name
    check_hierarchy(modules, graph, netlist=True)
    check_ports(modules[top], ports.inputs, ports.outputs)
    paths = instances(graph, top)
    copies = Counter(paths.values())
    if copies["Pe"] != 16 or copies["ConvEngine"] != 1 or copies["TileQueue"] != 1:
        raise ValueError("wrong array or storage instance count")
    expected = storage(ram)
    counts, arrays = {}, {}
    gates = target == "gates"
    for unit, module in modules.items():
        if module.get("memories"):
            raise ValueError(f"{unit}: uncollected memory")
        allowed = ALLOWED.get(target, frozenset())
        if unit in expected:
            allowed |= {"$_DFFE_PP_"} if gates else {"$mem_v2"}
        primitives = []
        for cell in module["cells"].values():
            kind = cell["type"]
            if kind in modules:
                for key in ("clk", "rst", "clear"):
                    if key in cell["connections"] and key in module["ports"]:
                        same(cell["connections"][key], module["ports"][key]["bits"], f"{unit}.{key}")
                continue
            if kind.startswith("$mem") and unit not in expected:
                raise ValueError(f"{unit}: unplanned storage")
            if target in ALLOWED and kind not in allowed:
                raise ValueError(f"{unit}: unexpected {kind}")
            if gates and any(len(b) != 1 for b in cell["connections"].values()):
                raise ValueError("wide direct gate pin")
            primitives.append(cell)
        if unit in expected:
            if copies[unit] != 1:
                raise ValueError(f"{unit}: unexpected replication")
            image = {"BootRom": rom_image, ram: ram_image}.get(unit)
            arrays[unit] = (gate_map if gates else memory_map)(module, expected[unit], unit == "BootRom", image)
        counts[unit] = dict(copies=copies[unit], cells=len(primitives), flops=flops(primitives))
    slots(modules["TileQueue"], sorted(BANKS), gates)
    state = sum(v["flops"]*v["copies"] for v in counts.values())
    return dict(definitions=len(graph), instances=len(paths), units=counts, memories=arrays,
                rom_sha256=sha256(rom_image).hexdigest(), ram_sha256=sha256(ram_image).hexdigest(),
                flops=state, primitives=sum(v["cells"]*v["copies"] for v in counts.values()))


def flat_graph(modules, ports):
    if set(modules) != {ports.name}:
        raise ValueError("incomplete flattening")
    top = modules[ports.name]
    check_ports(top, ports.inputs, ports.outputs)
    cells = {k: v for k, v in top["cells"].items() if v["type"] != "$scopeinfo"}
    cost = mapped(dict(cells=cells))
    metrics = logic(top["cells"].values())
    metrics["path"] = longest(top)
    if (cost["cells"] != cost["flops"]+metrics["combinational"]
            or metrics["depth"] != sum(metrics["path"]["gates"].values())):
        raise ValueError("inconsistent combinational cost or depth")
    return dict(**cost, **metrics)


def inspect(folder, ports, graph, target):
    modules = json.loads((folder/"hierarchy.json").read_bytes())["modules"]
    same(graph[TOP], ROOTS, TOP)
    for key, children in device.GRAPH.items():
        same(graph[key], children, key)
    links(modules)
    raw = raw_graph(modules, target, ports, graph, "ScratchRam", firmware.image(), layout.initial())
    del modules
    flat = flat_graph(json.loads((folder/"cells.json").read_bytes())["modules"], ports)
    return dict(raw=raw, mapped=flat)
