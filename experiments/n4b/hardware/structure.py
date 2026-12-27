"""Reconcile each routed bus and the physical memories with the selected image."""
from functools import cache
import json

from ...conv.hardware.structure import connections
from ...n4a import layout
from ...n4a.hardware.structure import flat_graph, raw_graph, same, uart_links
from ...r6c import MASTER, SLAVE, STATUS
from .. import dma, firmware
from ..generate import CMD, CORE, DEBUG, LITE, LOCAL, OBSERVED, TOP


def decode(top):
    # Repeated address-select expressions on VALID are emitted separately
    # at the physical port and at the observation pin. Compare their input
    # cones, stopping at all state and non-Boolean boundaries.
    drivers = {}
    for cell in top["cells"].values():
        if cell["type"] in ("$and", "$_AND_", "$not", "$_NOT_", "$logic_not"):
            pins = cell["connections"]
            if all(len(b) == 1 for b in pins.values()):
                drivers[pins["Y"][0]] = (cell["type"], [pins[k][0] for k in ("A", "B") if k in pins])

    @cache
    def expr(bit):
        if bit not in drivers:
            return bit
        op, inputs = drivers[bit]
        return op, tuple(expr(v) for v in inputs)

    return expr


def links(modules):
    top = modules[TOP]
    ports = {name: p["bits"] for name, p in top["ports"].items()}
    wires = {name: cell["connections"] for name, cell in top["cells"].items()}
    for unit, name, width in (("boot", "probe_rom", 8), ("shared", "probe_ram", 10)):
        same(wires[unit]["scan"], ports["scan"], unit)
        same(wires[unit]["scan_addr"], ports["scan_addr"][:width], unit)
        same(wires[unit]["probe"], ports[name], unit)
    same(wires["shared"]["inject"], ports["inject"], "inject")
    expr = decode(top)
    for prefix, unit, tag in (("m0_", "bridge", ""), ("cfg_", "control", ""),
                              ("uart_", "apb", ""), ("c_", "shared", "c_")):
        for pin in LITE:
            actual, probe = wires[unit][tag+pin], ports[prefix+pin]
            if pin in ("awvalid", "wvalid", "arvalid"):
                actual, probe = [expr(k) for k in actual], [expr(k) for k in probe]
            same(actual, probe, prefix+pin)
    for pin in LOCAL:
        cpu = {"req_data": "wdata", "rsp_data": "rdata"}.get(pin, pin)
        same(wires["bridge"][pin], wires["cpu"][cpu], "local."+pin)
        same(wires["bridge"][pin], ports["local_"+pin], "local_"+pin)
    for pin in OBSERVED:
        same(wires["cpu"][pin], ports[pin], pin)
    for pin in MASTER | SLAVE:
        same(wires["dma"][pin], wires["shared"]["d_"+pin], "shared.d_"+pin)
        same(wires["dma"][pin], ports["d_"+pin], "d_"+pin)
    for pin in CMD | STATUS | dma.DEBUG:
        same(wires["dma"][pin], ports[pin], "dma."+pin)
        if pin in CMD or pin in ("done", "busy", "error"):
            same(wires["control"][pin], ports[pin], "control."+pin)
    for pin, physical in DEBUG.items():
        same(wires["shared"][physical], ports[pin], "shared."+pin)
    if ports["rd_data"] == ports["mem_rd_data"]:
        raise ValueError("physical read aliased to CPU register data")
    same(wires["cpu"]["meip"], wires["dma"]["irq"], "CPU interrupt")
    same(wires["cpu"]["meip"], ports["meip"], "meip")
    core = modules[CORE]
    same(core["cells"]["csr"]["connections"]["meip"], core["ports"]["meip"]["bits"], "csr.meip")
    uart_links(top, wires["apb"], wires["uart"], ports)
    connections(modules["ReConv"])


def inspect(folder, ports, graph, target, *, profile):
    modules = json.loads((folder/"hierarchy.json").read_bytes())["modules"]
    links(modules)
    raw = raw_graph(modules, target, ports, graph, "SharedRam", firmware.image(profile), layout.initial())
    del modules
    flat = flat_graph(json.loads((folder/"cells.json").read_bytes())["modules"], ports)
    return dict(raw=raw, mapped=flat)
