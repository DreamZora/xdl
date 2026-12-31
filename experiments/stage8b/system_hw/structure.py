"""Read back storage topology, bit order, image contents and retained hardware."""
from collections import Counter
from hashlib import sha256

from ...interconnect.generate import FORWARD, REVERSE
from ...stage7a.runner import check_hierarchy, check_ports
from ...stage8a.small import ALLOWED
from ...stage8a.system_netlist import wiring
from ..hardware.audit import mapped as gate_count
from ..mcu import SIZE

TOP = "NativeMcu"
DEPTH = SIZE // 4
WIDTH = 32


def image_bytes(bits, name):
    if len(bits) != SIZE * 8 or set(bits) - {"0", "1"}:
        raise ValueError(f"{name}: incomplete or unknown initialization")
    return int(bits, 2).to_bytes(SIZE, "little")


def array(module, name, image, writes):
    """Inspect the collected RTL or the original word-level RTLIL cell."""
    cells = [c for c in module["cells"].values() if c["type"].startswith("$mem")]
    if len(cells) != 1 or cells[0]["type"] != "$mem_v2":
        raise ValueError(f"{name}: expected one collected memory")
    parameters = cells[0]["parameters"]
    shape = dict(SIZE=DEPTH, WIDTH=WIDTH, ABITS=8, OFFSET=0,
                 RD_PORTS=1, WR_PORTS=writes, RD_CLK_ENABLE=0)
    if writes:
        shape.update(WR_CLK_ENABLE=1, WR_CLK_POLARITY=1)
        if cells[0]["connections"]["WR_CLK"] != module["ports"]["clk"]["bits"]:
            raise ValueError(f"{name}: wrong write clock")
    for key, expected in shape.items():
        if int(parameters[key], 2) != expected:
            raise ValueError(f"{name}: expected {key}={expected}, got {parameters[key]}")
    if image_bytes(parameters["INIT"], name) != image:
        raise ValueError(f"{name}: different initialization or bit order")
    return dict(depth=DEPTH, width=WIDTH, reads=1, writes=writes,
                initial_sha256=sha256(image).hexdigest())


def gate_words(module, image):
    """Each initialized RAM bit must have a separate enabled positive-edge DFF."""
    driver_bits = set()
    for cell in module["cells"].values():
        if cell["type"] != "$_DFFE_PP_":
            continue
        bits = cell["connections"]
        if bits["C"] != module["ports"]["clk"]["bits"]:
            raise ValueError("ScratchRam: wrong write clock")
        q, = bits["Q"]
        if type(q) is not int or q in driver_bits:
            raise ValueError("ScratchRam: aliased or constant DFF output")
        driver_bits.add(q)
    if len(driver_bits) != WIDTH * DEPTH:
        raise ValueError("ScratchRam: lost or duplicated data flops")
    actual = bytearray()
    for address in range(DEPTH):
        name = f"xumi$cells${address}"
        net = module["netnames"][name]
        bits = set(net["bits"])
        if len(bits) != WIDTH or not driver_bits.issuperset(bits):
            raise ValueError(f"ScratchRam: shared or missing row at {address}")
        driver_bits.difference_update(bits)
        init = net["attributes"].get("init", "")
        if len(init) != WIDTH or set(init) - {"0", "1"}:
            raise ValueError(f"ScratchRam: unknown row at {address}")
        actual.extend(int(init, 2).to_bytes(4, "little"))
    if actual != image:
        raise ValueError("ScratchRam: changed gate initialization")
    return dict(data_flops=WIDTH * DEPTH, initial_sha256=sha256(actual).hexdigest())


def gate_rom(module, image):
    """Yosys JSON net bits are least significant first, unlike INIT strings."""
    for address in range(DEPTH):
        bits = module["netnames"][f"xumi$cells${address}"]["bits"]
        word = int.from_bytes(image[4*address:4*address+4], "little")
        if bits != list(f"{word:032b}"[::-1]):
            raise ValueError(f"BootRom: wrong constant at {address}")
    return dict(constant_words=DEPTH, initial_sha256=sha256(image).hexdigest())


def links(top):
    """Check every field, including request fields not toggled by a program."""
    ports = top["ports"]
    board = top["cells"]["board"]["connections"]
    for pin, bits in board.items():
        if bits != ports[pin]["bits"]:
            raise ValueError(f"board.{pin}: changed bit order or observer")
    for unit, bus, probe in (("boot", "s0", "probe_rom"), ("scratch", "s1", "probe_ram")):
        actual = top["cells"][unit]["connections"]
        for pin in ("clk", "rst", "scan", "scan_addr"):
            if actual[pin] != ports[pin]["bits"]:
                raise ValueError(f"{unit}.{pin}: wrong control")
        if actual["probe"] != ports[probe]["bits"]:
            raise ValueError(f"{unit}: wrong probe")
        for pin in FORWARD | REVERSE:
            if actual[pin] != board[f"{bus}_{pin}"]:
                raise ValueError(f"{unit}.{pin}: mismatched {bus} connection")


def inventory(modules, case, target):
    reference = case.reference
    check_hierarchy(modules, case.graph, netlist=True)
    check_ports(modules[TOP], case.ports.inputs, case.ports.outputs)
    if case.graph[TOP] != dict(board="Mcu", boot="BootRom", scratch="ScratchRam"):
        raise ValueError("expected distinct MCU, ROM and RAM instances")
    links(modules[TOP])
    copies = Counter()
    queue = [TOP]
    while queue:
        unit = queue.pop()
        copies[unit] += 1
        queue.extend(case.graph[unit].values())
    result = dict(definitions=len(modules), children=sum(copies.values())-1)
    if result["children"] != case.record["children"] + 3:
        raise ValueError("unexpected expanded instance count")
    if case.stage == "r6a2":
        result["interrupts"] = wiring(modules)
    for unit, module in modules.items():
        if module.get("memories"):
            raise ValueError(f"{unit}: uncollected memory")
        allowed = ALLOWED.get(target, set())
        if unit == "ScratchRam" and target == "gates":
            allowed |= {"$_DFFE_PP_"}
        if unit in ("BootRom", "ScratchRam") and target == "rtlil":
            allowed |= {"$mem_v2"}
        for cell in module["cells"].values():
            kind = cell["type"]
            if kind in modules:
                continue
            if kind.startswith("$mem") and unit not in ("BootRom", "ScratchRam"):
                raise ValueError(f"{unit}: unexpected memory")
            if target in ALLOWED:
                if kind not in allowed:
                    raise ValueError(f"{target} {unit}: unexpected primitive {kind}")
                if target == "gates" and any(len(p) != 1 for p in cell["connections"].values()):
                    raise ValueError(f"{unit}: multi-bit gate pin")
    if target == "gates":
        result["boot"] = gate_rom(modules["BootRom"], reference.rom)
        result["scratch"] = gate_words(modules["ScratchRam"], reference.ram)
    else:
        result["boot"] = array(modules["BootRom"], "BootRom", reference.rom, 0)
        result["scratch"] = array(modules["ScratchRam"], "ScratchRam", reference.ram, 1)
    return result


def mapped(modules, ports):
    if set(modules) != {TOP}:
        raise ValueError("netlist was not flattened")
    top = modules[TOP]
    check_ports(top, ports.inputs, ports.outputs)
    # Flattening leaves scope metadata without any hardware pins.
    cells = {k: c for k, c in top["cells"].items() if c["type"] != "$scopeinfo"}
    result = gate_count(dict(cells=cells))
    if result["flops"] < WIDTH * DEPTH:
        raise ValueError("not enough flops for full RAM")
    return result
