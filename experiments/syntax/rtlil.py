"""Direct Yosys RTLIL export from one elaborated definition, without Verilog."""

from . import rtlil_channels, rtlil_memory
from .ir import width
from .rtlil_builder import Builder, Timing, cat, const


def declare(b, d):
    for direction, ports in (("input", d.inputs), ("output", d.outputs)):
        for name, kind in ports.items():
            b.wire(width(kind), name, direction=direction)
    sync = d.async_regs
    for name, kind in d.registers.items():
        b.wire(width(kind), name, sync=name in sync)
    for name, channel in d.channels.items():
        for field, kind, _ in channel.outputs():
            b.wire(width(kind), f"{name}.{field}")
    for ram in d.memories.values():
        b.wire(ram.width, ram.read.name)
    for name, inst in d.instances.items():
        for port in inst.signature.outputs:
            b.wire(width(port.kind), f"{name}.{port.name}")
    for name, value in d.wires.items():
        b.wire(value.width, name)


def timing(b, key, domain):
    if domain.edge == "both":
        domain.at.error("E_TARGET", "dual-edge state has no synthesizable RTLIL mapping")
    raw = Timing(b.ref(domain.clock), domain.edge == "rising",
                 b.ref(domain.reset) if domain.reset else None,
                 domain.active_high, domain.async_sync)
    if not raw.asynchronous:
        return raw
    # One release chain per domain, shared by registers, memories and channels.
    release = b.wire(2, f"xumi${key}$release", sync=True)
    b.ff(release, cat(b.part(release, 0, 1), const(0)), raw, initial=3)
    return Timing(raw.clock, raw.rising, b.part(release, 1, 1), True, True)


def emit(design, *, symbol=None):
    b = Builder(symbol or design.name)
    declare(b, design)
    clocks = {key: timing(b, key, domain) for key, domain in design.domains.items()}
    for node in design.nodes():
        b.values[node] = b.lower(node)
    for name, value in design.wires.items():
        b.connect(b.ref(name), b.expr(value))
    for name, inst in design.instances.items():
        pins = {pin: b.ref(actual) for pin, actual in inst.controls.items()}
        pins.update((pin, b.expr(arg)) for pin, arg in inst.inputs.items())
        pins.update((p.name, b.ref(f"{name}.{p.name}")) for p in inst.signature.outputs)
        b.cell("\\" + inst.signature.symbol, {}, pins, name=name)
    for name, value in design.drives.items():
        output, data = b.ref(name), b.expr(value)
        if design.latch:
            gate = design.latch
            b.cell("$dlatch", dict(WIDTH=output.width, EN_POLARITY=const(gate.high)),
                   dict(EN=b.ref(gate.gate), D=data, Q=output))
        else:
            b.connect(output, data)
    for name, value in design.updates.items():
        initial = design.initial.get(name)
        b.ff(b.ref(name), b.expr(value), clocks[design.owners[name]],
             initial=initial.value if initial else 0)
    for name, ram in design.memories.items():
        rtlil_memory.emit(b, name, ram, clocks[ram.domain])
    for name, channel in design.channels.items():
        rtlil_channels.emit(b, name, channel, clocks)
    return "\n".join([*b.lines, "end", ""])
