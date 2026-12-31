"""Read the actual four artifacts and check hierarchical wiring before flattening."""
from collections import Counter
import json
from time import perf_counter_ns

from ..axi_lite.protocol import structural_ports
from ..interconnect.measure import cold
from ..mcu.replay import command
from ..stage7a.runner import check_hierarchy, check_ports
from ..stage7d.measure import run
from ..syntax.check import simulate
from ..syntax.verify_rtl import write_dut, yosys_read
from .small import check_cells

RTL = ("sv", "v")
TARGETS = (*RTL, "rtlil", "gates")


def wiring(modules):
    """Yosys bit IDs are local to a module. Resolve the endpoints at each hop."""
    top = modules["Mcu"]
    units = top["cells"]
    expected = (units["uart"]["connections"]["uart_irq"] + top["ports"]["gpio_in"]["bits"][:1] +
                units["spi"]["connections"]["spi_irq"] + units["i2c"]["connections"]["i2c_irq"])
    actual = units["controller"]["connections"]["sources"]
    if len(actual) != 32 or len(set(expected)) != 4 or any(type(bit) is not int for bit in expected):
        raise ValueError("missing or merged controller input")
    for index, name in enumerate(("uart.uart_irq", "gpio_in[0]", "spi.spi_irq", "i2c.i2c_irq")):
        if actual[index] != expected[index]:
            raise ValueError(f"Mcu.controller.sources[{index}] expected {name}")
    names = ("msip", "mtip", "meip")
    for site, name in zip(("soft", "timebase", "controller"), names):
        if units[site]["connections"][name] != top["ports"][name]["bits"]:
            raise ValueError(f"Mcu.{site}.{name}: wrong source")
    module, path = top, "Mcu"
    for child in ("soc", "core", "cpu", "csr"):
        instance = module["cells"][child]
        seen = set()
        for field in (*names, "mcause", "mtval", "mepc"):
            bits = module["ports"][field]["bits"]
            if (instance["connections"][field] != bits or len(bits) != (1 if field in names else 32)
                    or len(set(bits)) != len(bits) or seen.intersection(bits)
                    or any(type(bit) is not int for bit in bits)):
                raise ValueError(f"{path}.{child}.{field}: alias or wrong bit order")
            seen.update(bits)
        path += "." + child
        module = modules[instance["type"]]
    return dict(endpoint=path, fields=[*names, "mcause", "mtval", "mepc"], source_bits=4)


def inventory(modules, case, target):
    ports, graph, _ = case.design
    check_hierarchy(modules, graph, netlist=True)
    check_ports(modules["Mcu"], ports.inputs, ports.outputs)
    result = {}
    if case.name != "traps":
        result["wiring"] = wiring(modules)
    copies = Counter()
    queue = ["Mcu"]
    while queue:
        unit = queue.pop()
        copies[unit] += 1
        queue.extend(graph[unit].values())
    if (copies != case.baseline["counts"]["copies"]
            or sum(copies.values()) != case.baseline["children"]+1):
        raise ValueError("different hierarchy or instance counts")
    if target not in RTL:
        kinds, bits = Counter(), 0
        for unit, n in copies.items():
            for cell in modules[unit]["cells"].values():
                if cell["type"] in modules:
                    continue
                kinds[cell["type"]] += n
                pins = cell["connections"]
                if target == "gates" and any(len(v) != 1 for v in pins.values()):
                    raise ValueError(f"{unit}: multi-bit gate pin")
                bits += n * len(pins.get("Q", ()))
        check_cells(target, kinds)
        if bits != case.baseline["counts"]["register_bits"]:
            raise ValueError(f"{target}: lost state, read back {bits} bits")
        result.update(raw_types=dict(kinds), raw_cells=sum(kinds.values()), raw_state_bits=bits)
    result.update(definitions=len(modules), children=sum(copies.values())-1)
    return result


def read_design(target):
    # proc invokes opt_expr and rewrites comparison cells even on structural RTLIL.
    read = yosys_read(target, "input") if target in RTL else "read_rtlil input.il"
    process = "proc; " if target in RTL else ""
    program = f"{read}; hierarchy -check -top Mcu; {process}check -assert; write_json hierarchy.json"
    if target not in RTL:
        program += "; write_verilog -noattr raw.v"
    return program


def build(folder, compiler, case, target, *, synthesize=True, check_rtl=True):
    """Measure cold Xumi and Yosys separately. Re-read and replay the same bytes."""
    cmd = ["/usr/bin/env", "PATH=", compiler, *command(case.folder, "Mcu"), "--emit", target]
    source, stats = cold(case.folder, cmd)
    # The CLI uses source-relative paths. Every output is produced in isolation.
    folder.mkdir()
    if target in RTL:
        if check_rtl and stats["sha256"] != case.baseline["rtl"][target]["sha256"]:
            raise ValueError(f"{target}: R6a RTL changed")
        (folder / f"input.{target}").write_bytes(source)
    else:
        (folder / "input.il").write_bytes(source)
    program = read_design(target)
    if synthesize:
        program += ("; synth -top Mcu -flatten -noabc; check -assert; scc -expect 0; "
                    "write_json cells.json; write_verilog -noattr netlist.v")
    _, _, ns, peak = run(["yosys", "-q", "-p", program], folder)
    cost = dict(export=stats, yosys=dict(ns=ns, peak_kib=peak), replay_ns={})
    modules = json.loads((folder / "hierarchy.json").read_text())["modules"]
    result = inventory(modules, case, target)
    result.update(bytes=stats["bytes"], sha256=stats["sha256"])
    if synthesize:
        module = json.loads((folder / "cells.json").read_text())["modules"]["Mcu"]
        ports, _, links = case.design
        check_ports(module, ports.inputs, ports.outputs)
        kinds = Counter(c["type"] for c in module["cells"].values())
        if any("LATCH" in k for k in kinds):
            raise ValueError(f"{target}: unexpected latch")
        result.update(cells=sum(kinds.values()), flip_flops=sum(n for k, n in kinds.items() if "DFF" in k),
                      structure=structural_ports(module, links))
    return result, cost


def play(folder, case, target, rows, *, netlist=False):
    raw = "raw.v" if target not in RTL else f"input.{target}"
    path = folder / ("netlist.v" if netlist else raw)
    mode = path.suffix[1:]
    start = perf_counter_ns()
    write_dut(folder, path.read_text(), mode)
    simulate(folder, case.design[0], rows, mode, simulation_timeout=120)
    return perf_counter_ns() - start
