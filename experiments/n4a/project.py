"""Assemble a one-master R4c board with a fourth, memory-mapped AXI target."""
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from ..interconnect.generate import (Config, EXAMPLES, FORWARD, REVERSE, TRACE, Window,
                                     fabric, harness, instance, materialize, ports)
from ..mcu.generate import APB, REPLY
from ..mcu.replay import command, files
from ..stage8b.system import image_text
from . import device, firmware, layout

TOP = "PollSoc"
INPUTS = dict(clk=1, rst=1, scan=1, scan_addr=10)
OUTPUTS = TRACE | {prefix + p: w for prefix in ("m0_", "s3_")
                   for p, w in (FORWARD | REVERSE).items()} | device.DEBUG | dict(
                       tx=1, probe_rom=32, probe_ram=32)
CFG = Config(1, tuple(Window(r.name, r.start, r.size) for r in layout.WINDOWS))


def ram():
    """Widen only the native R4c RAM and address decode, keeping byte writes."""
    text = (EXAMPLES / "storage/mcu/ScratchRam.xdl").read_text()
    for old, new, count in (
        ("0x80000400..0x800007ff", "0x80001000..0x80001fff", 1),
        ("scan_addr: uint[8]", "scan_addr: uint[10]", 1),
        ("depth 256", "depth 1024", 1),
        ("addr, 9, 2)", "addr, 11, 2)", 2),
        ("addr, 31, 10) == 2097153", "addr, 31, 12) == 524289", 2),
    ):
        if text.count(old) != count:
            raise ValueError(f"R4c RAM changed at {old}")
        text = text.replace(old, new)
    return text


def top_source():
    targets = ("boot", "scratch", "bridge", "device")
    bindings = {f"s{i}_{p}": f"{child}.{p}" for i, child in enumerate(targets) for p in REVERSE}
    body = [instance("soc", "CoreFabric", bindings)]
    extra = [dict(scan="scan", scan_addr="slice(scan_addr, 7, 0)"),
             dict(scan="scan", scan_addr="scan_addr"),
             {pin: f"uart.{pin}" for pin in REPLY}, {}]
    for i, (child, module) in enumerate(zip(targets, ("BootRom", "ScratchRam", "AxiApb", "ConvDevice"),
                                            strict=True)):
        pins = {pin: f"soc.s{i}_{pin}" for pin in FORWARD}
        body.append(instance(child, module, pins | extra[i]))
    uart = {p: f"bridge.{p}" for p in APB}
    uart.update(paddr="bridge.paddr & 15", rx="1")
    body.append(instance("uart", "ApbUart", uart))
    drivers = {name: "soc." + name for name in OUTPUTS}
    drivers.update({p: f"device.{p}" for p in device.DEBUG})
    drivers.update({k: v for k, v in bindings.items() if k.startswith("s3_")})
    drivers.update(tx="uart.tx", probe_rom="boot.probe", probe_ram="scratch.probe")
    return "\n".join([f"module {TOP}(", "    in clk: clock, in rst: bit,",
                      "    in scan: bit, in scan_addr: uint[10],",
                      ports([("", "out", OUTPUTS)]), ") {",
                      "    sync rising(clk) reset high(rst) {", *body,
                      *(f"        drive {k} = {v}" for k, v in drivers.items()),
                      "    }", "}", ""])


def prepare(work: Path):
    work.mkdir(parents=True, exist_ok=True)
    if any(work.iterdir()):
        raise ValueError("expected an empty N4a directory")
    layout.validate()
    materialize(work, "cpu")
    (work / "addresses.h").unlink()  # the original three ranges no longer apply
    (work / "CoreFabric.xdl").write_text(harness(CFG, True)[1])
    (work / "Fabric.xdl").write_text(fabric(CFG))
    for rel in ("storage/mcu/BootRom", "mcu/AxiApb", "mcu/ApbUart", "uart/UartTx", "fifo2/next"):
        path = EXAMPLES / (rel + ".xdl")
        (work / ("Fifo2.xdl" if rel == "fifo2/next" else path.name)).write_bytes(path.read_bytes())
    (work / "ScratchRam.xdl").write_text(ram())
    device.stage_sources(work)
    (work / f"{TOP}.xdl").write_text(top_source())
    args = command(work, TOP)
    images = {}
    for name, data in (("CODE", firmware.image()), ("DATA", layout.initial())):
        file = work / (name.lower()+".hex")
        file.write_text(image_text(data))
        images[name] = sha256(file.read_bytes()).hexdigest()
        args.extend(["--image", f"{name}={file.name}"])
    manifest = dict(top=TOP, args=args, windows=[vars(r) for r in CFG.targets],
                    sources=files(work), images=images)
    (work / "project.json").write_text(json.dumps(manifest, indent=2)+"\n")
    domain = SimpleNamespace(clock="clk", reset="rst", edge="rising", active_high=True,
                             async_sync=False)
    return SimpleNamespace(name=TOP, inputs=INPUTS, outputs=OUTPUTS, latch=None,
                           domains={"default": domain}), args
