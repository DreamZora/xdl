"""Materialize the CPU, control window, burst master and shared single-access RAM."""
import json
from types import SimpleNamespace

from ..axi_lite import bridge
from ..interconnect.generate import EXAMPLES, FORWARD, REVERSE, ports, instance
from ..interrupts.generate import OBSERVED
from ..interrupts.local import GRAPH
from ..mcu import replay
from ..stage7d.measure import digest
from ..stage8b.system import image_text, IMAGES
from . import CMD, STATUS, MASTER, SLAVE, firmware, shared

CORES = {"pipe": "PipeCore32", "old": "IrqCore32"}
TOP = "DmaSoc"
ADAPTER = "AxiBridge$CLEAR_WORD$1025"
LOCAL = {p: w for p, w in (bridge.INPUTS | bridge.OUTPUTS).items()
         if p not in FORWARD | REVERSE and p != "rst"}
LITE = FORWARD | REVERSE
INPUTS = dict(clk=1, rst=1, inject=1, scan=1, scan_addr=8)
EXTRA = dict(meip=1, probe_rom=32, probe_ram=32)
# Keep architectural writeback distinct from the RAM's physical read.
DEBUG = {("mem_rd_data" if k == "rd_data" else k): k for k in shared.DEBUG}


def disjoint(*groups):
    result = {}
    for group in groups:
        duplicates = result.keys() & group.keys()
        if duplicates:
            raise ValueError(f"ambiguous observation names: {sorted(duplicates)}")
        result.update(group)
    return result


OUTPUTS = disjoint(OBSERVED, CMD, STATUS, {k: shared.DEBUG[v] for k, v in DEBUG.items()}, EXTRA)
for prefix, fields in (("local_", LOCAL), ("m0_", LITE), ("cfg_", LITE),
                       ("c_", LITE), ("d_", MASTER | SLAVE)):
    OUTPUTS = disjoint(OUTPUTS, {prefix+k: v for k, v in fields.items()})


def graph(core):
    module = CORES[core]
    targets = dict(cpu=module, bridge=ADAPTER, boot="BootRom", control="DmaControl",
                   dma="DmaCopy", shared="SharedRam")
    return {TOP: targets, module: GRAPH["IrqCore32"], ADAPTER: {}, "BootRom": {},
            "DmaControl": {}, "DmaCopy": {"plan": "DmaPlan"}, "DmaPlan": {}, "SharedRam": {},
            **{name: {} for name in GRAPH["IrqCore32"].values()}}


def _port(unit, pins):
    return {p: f"{unit}.{p}" for p in pins}


def _tag(prefix, pins):
    return {prefix+p: value for p, value in pins.items()}


def top_source(core):
    """The CPU has exactly one request in flight. Its bridge presents AW and W together."""
    lines = [f"module {TOP}(", "    in clk: clock,",
             ports([("", "in", {p: w for p, w in INPUTS.items() if p != "clk"}),
                    ("", "out", OUTPUTS)]), ") {",
             "    sync rising(clk) reset high(rst) {",
             "        reg saved_cfg: bit = 0",
             "        let cfg_read = slice(bridge.araddr, 31, 4) == 512",
             "        let rom_read = slice(bridge.araddr, 31, 10) == 2097152",
             "        let cfg_write = slice(bridge.awaddr, 31, 4) == 512",
             "        let cfg_data = bridge.awvalid ? cfg_write : saved_cfg"]
    back = _port("bridge", ["req_ready", "rsp_valid", "rsp_error", "rsp_data"])
    request = _port("cpu", [p for p in LOCAL if p not in back]) | {"req_data": "cpu.wdata"}
    cpu = {("rdata" if k == "rsp_data" else k): src for k, src in back.items()}
    lines.append(instance("cpu", CORES[core], cpu | dict(msip="0", mtip="0", meip="dma.irq")))
    reply = dict(awready="cfg_write ? control.awready : shared.c_awready",
                 wready="cfg_data ? control.wready : shared.c_wready",
                 arready="cfg_read ? control.arready : rom_read ? boot.arready : shared.c_arready",
                 bvalid="control.bvalid | shared.c_bvalid",
                 bresp="control.bvalid ? control.bresp : shared.c_bvalid ? shared.c_bresp : 0",
                 rvalid="control.rvalid | boot.rvalid | shared.c_rvalid")
    for p in ("rdata", "rresp"):
        reply[p] = (f"control.rvalid ? control.{p} : boot.rvalid ? boot.{p} : "
                    f"shared.c_rvalid ? shared.c_{p} : 0")
    lines.extend(f"        let bus_{p} = {expr}" for p, expr in reply.items())
    bus = {p: "bus_"+p for p in reply}
    lines.append(instance("bridge", "AxiBridge", request | bus))
    fwd = _port("bridge", FORWARD)
    scan = dict(scan="scan", scan_addr="scan_addr")
    boot = fwd | dict(awvalid="0", wvalid="0", arvalid="bridge.arvalid & rom_read")
    lines.append(instance("boot", "BootRom", boot | scan))
    cfg = fwd | dict(awvalid="bridge.awvalid & cfg_write", wvalid="bridge.wvalid & cfg_data",
                     arvalid="bridge.arvalid & cfg_read")
    lines.append(instance("control", "DmaControl", cfg | _port("dma", ["busy", "done", "error"])))
    commands = _port("control", CMD)
    d_reply = _port("shared", ["d_"+p for p in SLAVE])
    lines.append(instance("dma", "DmaCopy", commands | {p: d_reply["d_"+p] for p in SLAVE}))
    mem = fwd | dict(awvalid="bridge.awvalid & !cfg_write", wvalid="bridge.wvalid & !cfg_data",
                     arvalid="bridge.arvalid & !cfg_read & !rom_read")
    clients = _tag("c_", mem) | _tag("d_", _port("dma", MASTER))
    lines.append(instance("shared", "SharedRam", clients | scan | dict(inject="inject")))
    lines.append("        next saved_cfg = bridge.awvalid ? cfg_write : saved_cfg")
    views = (_port("cpu", OBSERVED) | commands | _port("dma", STATUS)
             | {k: "shared."+v for k, v in DEBUG.items()}
             | dict(meip="dma.irq", probe_rom="boot.probe", probe_ram="shared.probe")
             | _tag("local_", request | back) | _tag("m0_", fwd | bus)
             | _tag("cfg_", cfg | _port("control", REVERSE)) | clients
             | _port("shared", ["c_"+p for p in REVERSE]) | d_reply)
    if views.keys() != OUTPUTS.keys():
        raise ValueError("incomplete top-level probe set")
    lines.extend(f"        drive {p} = {views[p]}" for p in OUTPUTS)
    return "\n".join([*lines, "    }", "}", ""])


def source_suffix(examples):
    # Only the frozen R6c/R7 inputs retain the original source names and hashes.
    return ".xdl" if examples == EXAMPLES else ".xum"


def materialize(work, core, profile, *, rebuild=False, examples=EXAMPLES):
    if any(work.iterdir()):
        raise ValueError("expected empty project directory")
    suffix = source_suffix(examples)
    deps = graph(core)
    rom = firmware.build(work/"fw", profile) if rebuild else firmware.image(profile)
    (work / f"{TOP}{suffix}").write_text(top_source(core))
    for unit in deps:
        if unit == TOP:
            continue
        name = unit.split("$")[0]
        directory = {"BootRom": "storage/mcu", "AxiBridge": "axi_lite", "SharedRam": "dma"}.get(
            name, "dma" if name.startswith("Dma") else "rv32")
        path = examples / directory / (name+suffix)
        (work/path.name).write_bytes(path.read_bytes())
    args = replay.command(work, TOP, suffix=suffix)
    for key, image in (("CODE", rom), ("DATA", firmware.data())):
        (work/IMAGES[key]).write_text(image_text(image))
        args.extend(["--image", f"{key}={IMAGES[key]}"])
    domain = SimpleNamespace(clock="clk", reset="rst", edge="rising", active_high=True, async_sync=False)
    design = SimpleNamespace(name=TOP, inputs=INPUTS, outputs=OUTPUTS, latch=None, domains={"default": domain})
    config = dict(version=1, top=TOP, clock="clk", reset="rst", sources=replay.files(work, suffix=suffix),
                  libraries=sorted(p.stem for p in work.glob("*" + suffix) if p.stem != TOP),
                  core=CORES[core], profile=profile, inject=int(profile == "retry"),
                  windows=dict(boot=[firmware.BASE, 1024], shared=[firmware.DATA, 1024],
                               control=[firmware.CONTROL, 16]),
                  images={k: dict(path=p, sha256=digest(work/p)) for k, p in IMAGES.items()})
    (work / "project.json").write_text(json.dumps(config, indent=2, sort_keys=True)+"\n")
    return design, deps, args
