"""Use the existing rising-edge, storage and event benches on actual trial sources."""

from functools import cache
import json
from types import SimpleNamespace

from ..baselines.runner import FORMATS, hardware, replay_hw
from ..stage6b import runner as events
from ..stage7a.runner import check_ports
from ..stage8a.clocks_check import check_clock
from ..stage8b.hardware.runner import synthesize
from ..syntax.verify_rtl import check_language, run, write_dut, yosys_read
from .cases import event_case


def logic(module):
    """Longest combinational chain in Yosys's flattened single-bit graph."""
    drivers = {}
    flops = 0
    for cell in module["cells"].values():
        kind, pins = cell["type"], cell["connections"]
        if kind == "$scopeinfo":
            continue
        if not kind.startswith("$_") or any(len(bits) != 1 for bits in pins.values()):
            raise ValueError(f"unexpected mapped cell {kind}")
        if "DFF" in kind:
            flops += 1
            continue
        output, = pins["Y"]
        if output in drivers:
            raise ValueError(f"duplicate driver for bit {output}")
        drivers[output] = [bits[0] for pin, bits in pins.items() if pin != "Y"]

    @cache
    def depth(bit):
        if bit not in drivers:
            return 0
        return 1 + max(depth(source) for source in drivers[bit])

    ports = module["ports"]
    result = dict(flops=flops, combinational=len(drivers),
                  depth=max((depth(bit) for bit in drivers), default=0))
    if "ready_out" in ports:
        source, = ports["ready_out"]["bits"]
        sink, = ports["ready_in"]["bits"]

        @cache
        def ready_path(bit):
            if bit == source:
                return 0
            if bit not in drivers:
                return None
            parents = [ready_path(x) for x in drivers[bit]]
            paths = [p for p in parents if p is not None]
            return 1 + max(paths) if paths else None

        result["ready_depth"] = ready_path(sink)
    return result


def replay_level(work, case, target, text, fault):
    context = event_case(case)
    if target in ("sv", "v"):
        write_dut(work, text, target)
        read = yosys_read(target) + "; proc"
        original = "dut." + target
    else:
        (work / "dut.il").write_text(text)
        read = "read_rtlil dut.il"
        original = "raw.v"
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top {case.name}; check -assert; "
        "write_json raw.json; write_verilog -noattr raw.v; "
        f"synth -top {case.name} -flatten -noabc; check -assert; scc -expect 0; "
        "write_json mapped.json; write_verilog -noattr mapped.v")
    if original == "raw.v":
        check_language(work, "v", "raw")
        if not fault:
            check_clock(context, json.loads((work / "raw.json").read_text())["modules"], target)
    check_language(work, "v", "mapped")
    if not fault:
        mapped = json.loads((work / "mapped.json").read_text())["modules"]
        check_clock(context, mapped, target, mapped=True)
    (work / "tb.sv").write_text(events.bench(context))
    for source in (original, "mapped.v"):
        run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", source, "tb.sv")
        trace = run(work, "vvp", "sim")
        if not fault:
            events.verify_rtl(context, trace, False)
            continue
        lines = trace.splitlines()
        if len(lines) != len(case.vectors)+1 or lines[-1] != "DONE":
            raise ValueError("incomplete event replay")
        n, _, pin, _, got = fault
        for i, (_, expected) in enumerate(case.vectors[:n], 1):
            values = expected if i < n else {**expected, pin: got}
            bits = "".join(str(v) if v is not None else "x" for v in values.values())
            if lines[i-1] != f"{i} {bits}":
                raise ValueError(f"{source} expected event {i} {bits}, got {lines[i-1]}")


def replay_fifo(work, case, target, text, fault):
    inputs = {n: w for n, w in case.inputs.items() if n != "clk"}
    storage = SimpleNamespace(top=case.name, ports=(inputs, case.outputs), mode="fifo",
                              width=case.params["W"], depth=case.params["D"])
    original, _ = synthesize(work, storage, target, text)
    for source in (original, "mapped.v"):
        dialect = source.split(".")[-1]
        if source != "dut." + dialect:
            (work / ("dut." + dialect)).write_bytes((work / source).read_bytes())
        replay_hw(work, case, dialect, fault)


def replay(work, case, target, text, fault):
    if case.name == "XLevelSync":
        replay_level(work, case, target, text, fault)
    elif case.name == "XFifo":
        replay_fifo(work, case, target, text, fault)
    else:
        hardware(work, SimpleNamespace(GRAPH=case.graph), case, target, text, fault, case.state_bits)
    mapped = json.loads((work / "mapped.json").read_text())["modules"][case.name]
    check_ports(mapped, case.inputs, case.outputs)
    cost = logic(mapped)
    if not fault:
        expected = case.state_bits
        if "ready_out" in case.inputs and not cost["ready_depth"]:
            raise ValueError(f"{case.key} missing combinational ready path")
        if case.name == "XFifo":
            expected += pointer_delta(mapped, target, case.params["D"])
        if cost["flops"] != expected:
            raise ValueError(f"{case.key} {target} expected {expected} flops, got {cost}")
    return cost


def pointer_delta(module, target, depth):
    """Account for Yosys memory_map address flops separately from the array."""
    nets = module["netnames"]
    if depth == 1:
        if any(nets[name]["bits"] != ["0"] for name in ("head", "tail")):
            raise ValueError("depth-one pointers were not folded")
        return -2
    extra = [bit for name, net in nets.items() if "$rdreg[" in name for bit in net["bits"]]
    width = (depth - 1).bit_length()
    state = {cell["connections"]["Q"][0] for cell in module["cells"].values()
             if "DFF" in cell["type"]}
    address = set(nets["head"]["bits"])
    if (len(extra) != (0 if target == "gates" else width) or len(address) != width
            or len(address.union(extra)) != width + len(extra)
            or not address.union(extra) <= state):
        raise ValueError(f"address register inventory changed: head {address}, read {extra}")
    return len(extra)
