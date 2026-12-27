"""Assemble the old interrupt core, command registers, UART and shared DMA port."""
import json
from types import SimpleNamespace

from ..interconnect.generate import EXAMPLES, FORWARD, REVERSE, ports, instance
from ..interrupts.generate import OBSERVED
from ..interrupts.local import GRAPH
from ..mcu import bridge, replay, uart
from ..mcu.generate import APB, REPLY
from ..n4a import layout
from ..r6c import STATUS, MASTER, SLAVE, shared
from ..r6c.generate import ADAPTER, DEBUG, LOCAL, LITE, EXTRA, disjoint, _port, _tag
from ..stage7d.measure import digest
from ..stage8b.system import image_text, IMAGES
from . import control, dma, firmware

TOP = "ConvDmaSoc"
CORE = "IrqCore32"
CMD = dict(start=1, ack=1, base=32)
INPUTS = dict(clk=1, rst=1, inject=1, scan=1, scan_addr=10)
OUTPUTS = disjoint(OBSERVED, CMD, STATUS, {k: shared.DEBUG[v] for k, v in DEBUG.items()},
                   EXTRA, dma.DEBUG, dict(tx=1))
for prefix, fields in (("local_", LOCAL), ("m0_", LITE), ("cfg_", LITE),
                       ("uart_", LITE), ("c_", LITE), ("d_", MASTER | SLAVE)):
    OUTPUTS = disjoint(OUTPUTS, _tag(prefix, fields))


def graph():
    targets = dict(cpu=CORE, bridge=ADAPTER, boot="BootRom", control="ConvControl",
                   dma="ConvDma", shared="SharedRam", apb="AxiApb", uart="ApbUart")
    return {TOP: targets, CORE: GRAPH[CORE], ADAPTER: {}, "BootRom": {},
            "ConvControl": {}, "SharedRam": {}, **bridge.GRAPH, **uart.GRAPH,
            **dma.GRAPH, **{name: {} for name in GRAPH[CORE].values()}}


def top_source():
    """A single outstanding CPU request routes W by the accepted or offered AW."""
    lines = [f"module {TOP}(", "    in clk: clock,",
             ports([("", "in", {p: w for p, w in INPUTS.items() if p != "clk"}),
                    ("", "out", OUTPUTS)]), ") {",
             "    sync rising(clk) reset high(rst) {",
             "        reg saved_cfg: bit = 0",
             "        reg saved_uart: bit = 0",
             "        let rom_read = slice(bridge.araddr, 31, 10) == 2097152"]
    for name, addr in (("cfg", firmware.CONTROL), ("uart", firmware.UART)):
        lines.extend([f"        let {name}_read = slice(bridge.araddr, 31, 4) == {addr >> 4}",
                      f"        let {name}_write = slice(bridge.awaddr, 31, 4) == {addr >> 4}",
                      f"        let {name}_data = bridge.awvalid ? {name}_write : saved_{name}"])
    back = _port("bridge", ["req_ready", "rsp_valid", "rsp_error", "rsp_data"])
    request = _port("cpu", [p for p in LOCAL if p not in back]) | {"req_data": "cpu.wdata"}
    cpu = {("rdata" if k == "rsp_data" else k): src for k, src in back.items()}
    lines.append(instance("cpu", CORE, cpu | dict(msip="0", mtip="0", meip="dma.irq")))
    reply = dict(awready="cfg_write ? control.awready : uart_write ? apb.awready : shared.c_awready",
                 wready="cfg_data ? control.wready : uart_data ? apb.wready : shared.c_wready",
                 arready=("cfg_read ? control.arready : uart_read ? apb.arready : "
                          "rom_read ? boot.arready : shared.c_arready"),
                 bvalid="control.bvalid | apb.bvalid | shared.c_bvalid",
                 bresp=("control.bvalid ? control.bresp : apb.bvalid ? apb.bresp : "
                        "shared.c_bvalid ? shared.c_bresp : 0"),
                 rvalid="control.rvalid | apb.rvalid | boot.rvalid | shared.c_rvalid")
    for p in ("rdata", "rresp"):
        reply[p] = (f"control.rvalid ? control.{p} : apb.rvalid ? apb.{p} : "
                    f"boot.rvalid ? boot.{p} : shared.c_rvalid ? shared.c_{p} : 0")
    lines.extend(f"        let bus_{p} = {expr}" for p, expr in reply.items())
    bus = {p: "bus_"+p for p in reply}
    lines.append(instance("bridge", "AxiBridge", request | bus))
    fwd = _port("bridge", FORWARD)
    boot = fwd | dict(awvalid="0", wvalid="0", arvalid="bridge.arvalid & rom_read",
                      scan="scan", scan_addr="slice(scan_addr, 7, 0)")
    lines.append(instance("boot", "BootRom", boot))
    def select(name):
        return fwd | dict(awvalid=f"bridge.awvalid & {name}_write",
                          wvalid=f"bridge.wvalid & {name}_data", arvalid=f"bridge.arvalid & {name}_read")
    cfg, serial = select("cfg"), select("uart")
    lines.append(instance("apb", "AxiApb", serial | _port("uart", REPLY)))
    lines.append(instance("uart", "ApbUart", _port("apb", APB) | dict(paddr="apb.paddr & 15", rx="1")))
    lines.append(instance("control", "ConvControl", cfg | _port("dma", ["busy", "done", "error"])))
    commands = _port("control", CMD)
    d_reply = _port("shared", ["d_"+p for p in SLAVE])
    lines.append(instance("dma", "ConvDma", commands | {p: d_reply["d_"+p] for p in SLAVE}))
    mem = fwd | dict(awvalid="bridge.awvalid & !cfg_write & !uart_write",
                     wvalid="bridge.wvalid & !cfg_data & !uart_data",
                     arvalid="bridge.arvalid & !cfg_read & !uart_read & !rom_read")
    clients = _tag("c_", mem) | _tag("d_", _port("dma", MASTER))
    scan = dict(scan="scan", scan_addr="scan_addr", inject="inject")
    lines.append(instance("shared", "SharedRam", clients | scan))
    for name in ("cfg", "uart"):
        lines.append(f"        next saved_{name} = bridge.awvalid ? {name}_write : saved_{name}")
    views = (_port("cpu", OBSERVED) | commands | _port("dma", STATUS | dma.DEBUG)
             | {k: "shared."+v for k, v in DEBUG.items()}
             | dict(meip="dma.irq", probe_rom="boot.probe", probe_ram="shared.probe", tx="uart.tx")
             | _tag("local_", request | back) | _tag("m0_", fwd | bus)
             | _tag("cfg_", cfg | _port("control", REVERSE))
             | _tag("uart_", serial | _port("apb", REVERSE)) | clients
             | _port("shared", ["c_"+p for p in REVERSE]) | d_reply)
    if views.keys() != OUTPUTS.keys():
        raise ValueError("incomplete top-level probe set")
    lines.extend(f"        drive {p} = {views[p]}" for p in OUTPUTS)
    return "\n".join([*lines, "    }", "}", ""])


def materialize(work, profile, *, rebuild=False):
    work.mkdir(exist_ok=True, parents=True)
    if any(work.iterdir()):
        raise ValueError("expected empty project directory")
    deps = graph()
    rom = firmware.build(work/"fw", profile) if rebuild else firmware.image(profile)
    (work / f"{TOP}.xdl").write_text(top_source())
    control.stage_sources(work)
    dma.stage_sources(work)
    for rel in ("storage/mcu/BootRom", "mcu/AxiApb", "mcu/ApbUart", "uart/UartTx",
                "fifo2/next", "interconnect/AxiInbox", "axi_lite/AxiBridge",
                *("rv32/"+unit for unit in (CORE, *GRAPH[CORE].values()))):
        path = EXAMPLES / (rel+".xdl")
        (work / ("Fifo2.xdl" if rel == "fifo2/next" else path.name)).write_bytes(path.read_bytes())
    args = replay.command(work, TOP)
    for key, image in (("CODE", rom), ("DATA", layout.initial())):
        (work/IMAGES[key]).write_text(image_text(image))
        args.extend(["--image", f"{key}={IMAGES[key]}"])
    domain = SimpleNamespace(clock="clk", reset="rst", edge="rising", active_high=True, async_sync=False)
    design = SimpleNamespace(name=TOP, inputs=INPUTS, outputs=OUTPUTS, latch=None, domains={"default": domain})
    config = dict(version=1, top=TOP, clock="clk", reset="rst", sources=replay.files(work),
                  libraries=sorted(p.stem for p in work.glob("*.xdl") if p.stem != TOP),
                  core=CORE, profile=profile, inject=int(profile.endswith("_retry")),
                  windows=dict(boot=[firmware.BASE, len(rom)], shared=[firmware.RAM, control.SIZE],
                               control=[firmware.CONTROL, 16], uart=[firmware.UART, 16]),
                  images={k: dict(path=p, sha256=digest(work/p)) for k, p in IMAGES.items()})
    (work / "project.json").write_text(json.dumps(config, indent=2, sort_keys=True)+"\n")
    return design, deps, args
