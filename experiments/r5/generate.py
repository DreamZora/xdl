"""Replace only the MCU interconnect. Keep the three original leaf interfaces."""
import json
from string import Template
from types import SimpleNamespace

from ..interconnect.generate import EXAMPLES, FORWARD, REVERSE, instance, leaf_routes, ports
from ..interrupts import generate as irq
from ..machine.generate import core_wrapper
from ..mcu import generate as board, replay
from ..stage8b import system as storage

AHB = EXAMPLES / "ahb"
REQUEST = dict(htrans=2, hsize=3, haddr=32, hwrite=1, hwdata=32, hprot=4, hburst=3, hmastlock=1)
RESPONSE = dict(hready=1, hresp=1, hrdata=32)
LEAVES = range(3)


def fabric(fast=False):
    spec = [("", "in", REQUEST), ("", "out", RESPONSE)]
    for i in LEAVES:
        spec.extend([(f"s{i}_", "out", FORWARD), (f"s{i}_", "in", REVERSE)])
    mux, drivers = leaf_routes(LEAVES)
    template = Template((AHB / "AhbFabric.xdl.in").read_text())
    return template.substitute(ports=ports(spec), mux="\n".join(mux), fast=int(fast),
                               registered=int(not fast), drivers="\n".join(drivers))


def subsystem():
    """Keep CPU, CSR and peripheral instance paths stable across the switch."""
    spec = [("", "out", REQUEST | RESPONSE | irq.OBSERVED), ("", "in", dict.fromkeys(irq.LINES, 1))]
    core = {p: "fabric."+p for p in RESPONSE} | {p: p for p in irq.LINES}
    links = {p: "core."+p for p in REQUEST}
    drivers = {p: "core."+p for p in REQUEST | irq.OBSERVED} | {p: "fabric."+p for p in RESPONSE}
    for i in LEAVES:
        prefix = f"s{i}_"
        spec.extend([(prefix, "out", FORWARD), (prefix, "in", REVERSE)])
        links.update({prefix+p: prefix+p for p in REVERSE})
        drivers.update({prefix+p: "fabric."+prefix+p for p in FORWARD})
    lines = ["module CoreFabric(", "    in clk: clock, in rst: bit,", ports(spec), ") {",
             "    sync rising(clk) reset high(rst) {", instance("core", "CoreAhb", core),
             instance("fabric", "AhbFabric", links)]
    lines.extend(f"        drive {p} = {source}" for p, source in drivers.items())
    return "\n".join([*lines, "    }", "}", ""])


def peripherals():
    observed = irq.OBSERVED | REQUEST | RESPONSE
    spec = [("", "out", observed)]
    soc = irq.LINES.copy()
    drivers = {p: "soc."+p for p in observed}
    for i in LEAVES:
        prefix = f"s{i}_"
        spec.extend([(prefix, "out", FORWARD), (prefix, "out" if i == 2 else "in", REVERSE)])
        soc.update({prefix+p: ("bridge." if i == 2 else prefix)+p for p in REVERSE})
        drivers.update({prefix+p: "soc."+prefix+p for p in FORWARD})
    drivers.update({"s2_"+p: "bridge."+p for p in REVERSE})
    return board.board_source(board.SLOTS + irq.SLOTS, 0x1000, spec, soc,
                              [f"        drive {pin} = {src}" for pin, src in drivers.items()],
                              {"controller": {"sources": irq.SOURCES}})


def replace(work, case, *, fast=False):
    """Switch a freshly verified R5.1 project in its temporary build directory."""
    graph = case.graph
    for name in ("CoreAxi", "AxiBridge$CLEAR_WORD$1025", "BusGrant$MODE$1", "Fabric"):
        del graph[name]
        (work / (name.split("$")[0]+".xdl")).unlink()
    graph.update(CoreFabric=dict(core="CoreAhb", fabric="AhbFabric"),
                 CoreAhb=dict(cpu="IrqCore32", bridge="AhbBridge"), AhbFabric={}, AhbBridge={})
    inputs = {p: width for p, width in case.ports.inputs.items()
              if p not in storage.SCAN and not p.startswith("m1_")}
    outputs = {p: width for p, width in case.ports.outputs.items()
               if p not in storage.REPLIES and p not in storage.PROBES and not p.startswith(("m0_", "m1_"))}
    inputs.update({p: case.ports.outputs[p] for p in storage.REPLIES})
    mcu = SimpleNamespace(name="Mcu", inputs=inputs, outputs=outputs | REQUEST | RESPONSE,
                          domains=case.ports.domains)
    top, wrapper = storage._wrapper(mcu, graph)
    sources = dict(CoreFabric=subsystem(), AhbFabric=fabric(fast),
                   CoreAhb=core_wrapper("CoreAhb", "IrqCore32", "AhbBridge", REQUEST, RESPONSE,
                                        irq.OBSERVED, dict.fromkeys(irq.LINES, 1)),
                   AhbBridge=(AHB / "AhbBridge.xdl").read_text(), Mcu=peripherals(), NativeMcu=wrapper)
    for name, content in sources.items():
        (work / f"{name}.xdl").write_text(content)
    manifest = work / "project.json"
    config = json.loads(manifest.read_bytes())
    files = replay.files(work)
    if {name.split("$")[0]+".xdl" for name in graph} != files.keys():
        raise ValueError("stale library or missing source")
    config.update(top=top.name, masters=1, policy="single", bus="ahb-lite",
                  response="direct" if fast else "registered",
                  libraries=sorted(p.stem for p in work.glob("*.xdl") if p.stem != top.name),
                  sources=files)
    manifest.write_text(json.dumps(config, indent=2, sort_keys=True)+"\n")
    case.ports = top
    case.args = replay.command(work, top.name)
    for key, path in storage.IMAGES.items():
        case.args.extend(["--image", f"{key}={path}"])
    # One arbiter and two master inboxes removed. The APB inbox remains.
    case.record = dict(case.record, children=case.record["children"]-3)
