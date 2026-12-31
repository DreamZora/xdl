"""Lower role pairs to MCU pin bindings and stream simulation wires."""
from hashlib import sha256
from pathlib import Path

from ...baselines import fixed, rle, runner
from ...example_history import ROOT as HISTORY
from ...interconnect.generate import instance
from ...mcu.generate import PROFILES, SLOTS
from . import Pin, connect, load_ports


def types(widths):
    return {key: "bit" if width == 1 else f"uint[{width}]" for key, width in widths.items()}


# Shapes belong to this library. Address decode and response arbitration belong to the board.
REQUEST = types(dict(psel=1, penable=1, pwrite=1, paddr=32, pwdata=32, pstrb=4, pprot=3))
RESPONSE = types(dict(pready=1, pslverr=1, prdata=32))


def expand(work, profile):
    bridge = load_ports(work / "AxiApb.xdl", "bridge")
    slots = SLOTS[:4] if profile == "basic" else SLOTS.copy()
    slots += [(f"extra{i}", "ApbGpio", {}, {}) for i in range(PROFILES[profile])]
    base = 0x2000 if profile == "moved" else 0x1000
    local = Pin("local_addr", "out", "uint[32]", "Mcu.local_addr")
    lines = []
    returns = {key: [] for key in RESPONSE}
    for i, (site, module, extra, _) in enumerate(slots):
        target = load_ports(work / f"{module}.xdl", site)
        sel = f"select_{site}"
        lines.append(f"        let {sel} = bridge.psel & (slice(bridge.paddr, 31, 4) == {base//16+i})")
        changes = [("psel", Pin(sel, "out", "bit", f"Mcu.{sel}")), ("paddr", local)]
        links = connect(REQUEST, RESPONSE, bridge, target, changes)
        bindings = {p: links[p][0].name for p in REQUEST}
        bindings.update({p: p for p in extra})
        if module == "ApbGpio":
            bindings["gpio_in"] = "gpio_in"
        lines.append(instance(site, module, bindings))
        for pin in RESPONSE:
            returns[pin].append(f"{sel} ? {links[pin][0].name}")
    defaults = dict(pready="1", pslverr="(bridge.psel & bridge.penable)", prdata="0")
    for pin, terms in returns.items():
        mux = " :\n            ".join(terms)
        lines.append(f"        let bus_{pin} = {mux} : {defaults[pin]}")
    return ("\n".join(lines) + "\n").encode()


def lower(work, profile):
    path = work / "Mcu.xdl"
    old = path.read_bytes()
    a = old.index(b"        let select_uart =")
    b = old.index(b"        inst bridge =", a)
    new = old[:a] + expand(work, profile) + old[b:]
    if new != old:
        raise ValueError(f"{profile}: generated MCU differs from R4c")
    path.write_bytes(new)
    return new.count(b"\n"), sha256(new).hexdigest()


ROOT = Path(__file__).resolve().parents[3]
PAYLOAD = {
    fixed: (dict(seq_in=16, a=8, b=8, addend=16), dict(seq_out=16, y=8)),
    rle: (dict(data_in=8, last_in=1), dict(data_out=8, length_out=8, last_out=1)),
}


def streams(spec, swap=None):
    dut = load_ports(HISTORY / spec.SOURCES[0], Path(spec.SOURCES[0]).stem)
    bench = {}
    for direction, widths in (("out", spec.INPUTS), ("in", spec.OUTPUTS)):
        for name, kind in types(widths).items():
            bench[name] = Pin("bench." + name, direction, kind, spec.__name__)
    if swap:
        x, y = swap
        dut[x], dut[y] = dut[y], dut[x]
    channels = [(bench, dut, "in"), (dut, bench, "out")]
    inputs, outputs = {}, {}
    for (src, sink, suffix), payload in zip(channels, PAYLOAD[spec], strict=True):
        send = types({"valid_" + suffix: 1, **payload})
        accept = {"ready_" + suffix: "bit"}
        for driver, load in connect(send, accept, src, sink).values():
            wires = inputs if driver.name.startswith("bench.") else outputs
            wires[load.name.split(".")[1]] = driver.name.split(".")[1]
    if inputs.keys() != spec.INPUTS.keys() - {"rst"} or outputs.keys() != spec.OUTPUTS.keys():
        raise ValueError("incomplete stream projection")
    return inputs, outputs


def route(spec, swap=None):
    """Project bench stimulus to DUT inputs and expected bench values to DUT outputs."""
    inputs, outputs = streams(spec, swap)
    rows, _ = spec.suite()

    def observe(pins):
        return {source: pins[name] for name, source in outputs.items()}

    mapped = [(dict(rst=values["rst"], **{key: values[src] for key, src in inputs.items()}),
               observe(after), observe(before)) for values, after, before in rows]
    case = runner.interface(spec, mapped)
    original = runner.vectors_text(runner.interface(spec, rows))
    if not swap and runner.vectors_text(case) != original:
        raise ValueError("projection changed stream vectors")
    return case
