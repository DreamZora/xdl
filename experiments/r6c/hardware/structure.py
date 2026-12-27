"""Inspect the actual hierarchical design prior to flattening, then the replayed gate graph."""
from ...r5.hardware.paths import longest
from ...round2.enable.check import logic
from ...stage7a.runner import check_hierarchy, check_ports
from ...stage8a.small import ALLOWED
from ...stage8b.hardware.audit import mapped
from ...stage8b.system_hw.structure import array, gate_rom, gate_words
from .. import CMD, MASTER, SLAVE, firmware
from . import CORES, TOP

LOCAL = ("req_valid", "req_ready", "fetch", "addr", "write_en", "size_code", "strb",
         "rsp_valid", "rsp_ready", "rsp_error")
CONTROL = (*CMD, "busy", "done", "error")


def same(left, name, right, other):
    if left[name] != right[other]:
        raise ValueError(f"wrong connection or bit order for {name} → {other}")


def links(top, cpu):
    ports = {k: v["bits"] for k, v in top["ports"].items()}
    wires = {k: v["connections"] for k, v in top["cells"].items()}
    for key in ("boot", "shared", "bridge", "cpu", "control", "dma"):
        for pin in ("clk", "rst"):
            same(wires[key], pin, ports, pin)
    for unit, probe in (("boot", "probe_rom"), ("shared", "probe_ram")):
        for pin in ("scan", "scan_addr"):
            same(wires[unit], pin, ports, pin)
        same(wires[unit], "probe", ports, probe)
    for pin in MASTER | SLAVE:
        same(wires["dma"], pin, wires["shared"], f"d_{pin}")
    for pin in CONTROL:
        same(wires["dma"], pin, wires["control"], pin)
    for pin in LOCAL:
        same(wires["cpu"], pin, wires["bridge"], pin)
    same(wires["cpu"], "wdata", wires["bridge"], "req_data")
    same(wires["cpu"], "rdata", wires["bridge"], "rsp_data")
    same(wires["dma"], "irq", wires["cpu"], "meip")
    same(wires["cpu"], "rd_data", ports, "rd_data")
    same(wires["shared"], "rd_data", ports, "mem_rd_data")
    if ports["rd_data"] == ports["mem_rd_data"]:
        raise ValueError("architectural and physical reads cannot share a probe")
    # Yosys identifiers are local to each module. Start again inside the CPU.
    same(cpu["cells"]["csr"]["connections"], "meip", {"meip": cpu["ports"]["meip"]["bits"]}, "meip")


def size(graph):
    pending = [TOP]
    instances = 0
    while pending:
        pending.extend(graph[pending.pop()].values())
        instances += 1
    return dict(definitions=len(graph), children=instances-1)


def inventory(modules, case, core, profile, target):
    check_hierarchy(modules, case.graph, netlist=True)
    check_ports(modules[TOP], case.ports.inputs, case.ports.outputs)
    roots = dict(cpu=CORES[core], bridge="AxiBridge$CLEAR_WORD$1025", dma="DmaCopy", control="DmaControl",
                 boot="BootRom", shared="SharedRam")
    if not roots.items() <= case.graph[TOP].items():
        raise ValueError(f"wrong top-level instance graph: {case.graph[TOP]}")
    links(modules[TOP], modules[CORES[core]])
    for key, module in modules.items():
        if module.get("memories"):
            raise ValueError(f"{key}: uncollected memory")
        allowed = ALLOWED.get(target, frozenset())
        if target == "gates" and key == "SharedRam":
            allowed |= {"$_DFFE_PP_"}
        if target == "rtlil" and key in ("BootRom", "SharedRam"):
            allowed |= {"$mem_v2"}
        for cell in module["cells"].values():
            kind = cell["type"]
            if kind in modules:
                continue
            if kind.startswith("$mem") and key not in ("BootRom", "SharedRam"):
                raise ValueError(f"{key}: unexpected memory")
            if target in ALLOWED and kind not in allowed:
                raise ValueError(f"{key}: unexpected cell {kind}")
            if target == "gates" and any(len(pin) != 1 for pin in cell["connections"].values()):
                raise ValueError(f"{key}: multi-bit gate pin")
    result = size(case.graph)
    rom, ram = firmware.image(profile), firmware.data()
    if target == "gates":
        result.update(boot=gate_rom(modules["BootRom"], rom), shared=gate_words(modules["SharedRam"], ram))
    else:
        result.update(boot=array(modules["BootRom"], "BootRom", rom, 0),
                      shared=array(modules["SharedRam"], "SharedRam", ram, 1))
    return result


def flattened(modules, ports):
    if set(modules) != {TOP}:
        raise ValueError("expected only the flattened top")
    top = modules[TOP]
    check_ports(top, ports.inputs, ports.outputs)
    cells = {k: v for k, v in top["cells"].items() if v["type"] != "$scopeinfo"}
    result = mapped(dict(cells=cells))
    metrics = logic(top["cells"].values())
    metrics["path"] = longest(top)
    return dict(mapped=result, logic=metrics)
