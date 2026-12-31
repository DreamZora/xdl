"""Generate a self-contained multi-file Xumi project from the R4b fabric."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from ..interconnect.generate import (Config, Window, EXAMPLES, FORWARD, REVERSE, TRACE,
                                     instance, ports, fabric, materialize as interconnect)

APB = dict(psel=1, penable=1, pwrite=1, paddr=32, pwdata=32, pstrb=4, pprot=3)
REPLY = dict(pready=1, pslverr=1, prdata=32)
PROFILES = {"basic": 0, "full": 0, "moved": 0, "scale": 76, "scale_plus": 77}
# Instance, module, board inputs and outputs. List position is a 16-byte slot.
SLOTS = [
    ("uart", "ApbUart", dict(rx=1), dict(tx=1, uart_irq=1)),
    ("gpio", "ApbGpio", dict(gpio_in=32), dict(gpio_out=32)),
    ("pwm_unit", "ApbPwm", {}, dict(pwm=1)),
    ("timer", "ApbTimer", {}, dict(timer_irq=1)),
    ("spi", "ApbSpi", dict(miso=1), dict(sclk=1, mosi=1, cs_n=1, spi_irq=1)),
    ("i2c", "ApbI2c", dict(scl_in=1, sda_in=1), dict(scl_low=1, sda_low=1, i2c_irq=1)),
    ("watchdog", "ApbWatchdog", {}, dict(wd_reset=1, wd_cause=1)),
]


def top_source(slots, base, *, trace=TRACE, core_links=None, slot_links=None):
    # m0 and s2 are internal, but both sides of each transfer are observable.
    spec = [("", "out", trace), ("m0_", "out", FORWARD | REVERSE),
            ("m1_", "in", FORWARD), ("m1_", "out", REVERSE)]
    soc = {"m1_"+p: "m1_"+p for p in FORWARD}
    soc.update(core_links or {})
    for i in range(3):
        prefix = f"s{i}_"
        spec.append((prefix, "out", FORWARD))
        spec.append((prefix, "out" if i == 2 else "in", REVERSE))
        soc.update({prefix+p: "bridge."+p if i == 2 else prefix+p for p in REVERSE})
    drives = []
    for prefix, direction, fields in spec:
        if direction == "out":
            for p in fields:
                ref = "bridge."+p if prefix == "s2_" and p in REVERSE else "soc."+prefix+p
                drives.append(f"        drive {prefix}{p} = {ref}")
    return board_source(slots, base, spec, soc, drives, slot_links)


def board_source(slots, base, spec, soc, drives, slot_links):
    """Finish the shared peripheral board from the selected CoreFabric boundary."""
    spec.append(("", "out", APB | REPLY))
    bindings = {p: "soc.s2_"+p for p in FORWARD} | {p: "bus_"+p for p in REPLY}
    body = [instance("soc", "CoreFabric", soc),
            "        let local_addr = bridge.paddr & 15"]
    drives.extend(f"        drive {p} = bridge.{p}" for p in APB)
    drives.extend(f"        drive {p} = bus_{p}" for p in REPLY)
    for i, (child, module, inputs, outputs) in enumerate(slots):
        # Override only the slot select and local address at each APB target.
        sel = f"select_{child}"
        body.append(f"        let {sel} = bridge.psel & (slice(bridge.paddr, 31, 4) == {base//16+i})")
        args = {p: f"bridge.{p}" for p in APB}
        args.update(psel=sel, paddr="local_addr")
        if module == "ApbGpio":
            args["gpio_in"] = "gpio_in"
        args.update({p: p for p in inputs})
        for pin, value in (slot_links or {}).get(child, {}).items():
            args[pin] = f"bind_{child}_{pin}"
            body.append(f"        let {args[pin]} = {value}")
        body.append(instance(child, module, args))
        spec.extend([("", "in", inputs), ("", "out", outputs)])
        drives.extend(f"        drive {p} = {child}.{p}" for p in outputs)
    for pin, default in (("pready", "1"), ("pslverr", "(bridge.psel & bridge.penable)"),
                         ("prdata", "0")):
        mux = " :\n            ".join(f"select_{child} ? {child}.{pin}" for child, *_ in slots)
        body.append(f"        let bus_{pin} = {mux} : {default}")
    body.append(instance("bridge", "AxiApb", bindings))
    lines = ["module Mcu(", "    in clk: clock, in rst: bit,", ports(spec), ") {",
             "    sync rising(clk) reset high(rst) {", *body, "", *drives, "    }", "}"]
    return "\n".join(lines) + "\n"


def materialize(work, name, *, trace=TRACE, cpu_sources=None, firmware_source="poll.S",
                extra_slots=(), core_links=None, slot_links=None, firmware_options=None):
    count = PROFILES[name]
    base = 0x2000 if name == "moved" else 0x1000
    slots = SLOTS[:4] if name == "basic" else SLOTS.copy()
    slots.extend((f"extra{i}", "ApbGpio", {}, {}) for i in range(count))
    inputs = dict.fromkeys(core_links, 1) if core_links else None
    interconnect(work, "cpu", trace=trace, cpu_sources=cpu_sources, core_inputs=inputs)
    cfg = Config(2, (Window("ROM", 0x80000000, 1024), Window("RAM", 0x80000400, 1024),
                     Window("IO", base, 4096)))
    (work / "Fabric.xdl").write_text(fabric(cfg))
    if base != 0x1000:
        path = work / "CoreAxi.xdl"
        path.write_text(path.read_text().replace("inst bridge = AxiBridge(",
                        f"inst bridge = AxiBridge[CLEAR_WORD = {base//4+1}]("))
    paths = {EXAMPLES / "mcu" / (s[1]+".xdl") for s in slots}
    paths.update((EXAMPLES / "mcu/AxiApb.xdl", EXAMPLES / "uart/UartTx.xdl"))
    for path in paths:
        (work / path.name).write_bytes(path.read_bytes())
    (work / "Fifo2.xdl").write_bytes((EXAMPLES / "fifo2/next.xdl").read_bytes())
    slots.extend(extra_slots)
    (work / "Mcu.xdl").write_text(top_source(slots, base, trace=trace,
                                             core_links=core_links, slot_links=slot_links))
    manifest = json.loads((work / "project.json").read_text())
    addresses = {s[0]: base + i*16 for i, s in enumerate(slots)}
    manifest.update(top="Mcu", libraries=sorted(p.stem for p in work.glob("*.xdl") if p.stem != "Mcu"),
                    windows=[vars(w) for w in cfg.targets], apb=addresses,
                    firmware=dict(source=firmware_source, full=name != "basic", io_page=base >> 12,
                                  entry=0x80000000, exit=0x80000400, linker="link.ld",
                                  **(firmware_options or {})),
                    sources={p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(work.glob("*.xdl"))})
    (work / "project.json").write_text(json.dumps(manifest, indent=2) + "\n")
    header = ["#ifndef XUMI_MAP_H", "#define XUMI_MAP_H"]
    for w in cfg.targets:
        header.extend([f"#define XUMI_{w.name}_BASE 0x{w.base:08x}u", f"#define XUMI_{w.name}_SIZE {w.size}u"])
    header.extend(f"#define XUMI_{k.upper()}_BASE 0x{v:08x}u" for k, v in addresses.items())
    (work / "addresses.h").write_text("\n".join([*header, "#endif", ""]))
    return "Mcu"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=PROFILES)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    if any(args.directory.iterdir()):
        parser.error("expected an empty directory")
    print(materialize(args.directory, args.name))
