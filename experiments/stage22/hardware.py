"""Check storage, synchronization and reverse paths on the emitted hardware."""
import json
from types import SimpleNamespace

from ..baselines.runner import DIRECT, FORMATS, hardware, replay_hw
from ..rtl_map.audit import require
from ..stage6b import runner as events
from ..stage7a.runner import check_hierarchy, check_ports
from ..stage8a.clocks_check import check_clock
from ..stage8b.hardware.audit import direct, shape
from ..stage13.cases import event_case
from ..stage13.hardware import logic
from ..syntax.verify_rtl import check_language, run, write_dut, yosys_read


def level(work, case, source, fault):
    context = event_case(case)
    (work / "tb.sv").write_text(events.bench(context))
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", source, "tb.sv")
    trace = run(work, "vvp", "sim")
    if not fault:
        events.verify_rtl(context, trace, False)
        return
    n, _, signal, _, got = fault
    lines = trace.splitlines()
    require(len(lines) == len(case.vectors)+1 and lines[-1] == "DONE", "incomplete event run")
    for i, (_, expected) in enumerate(case.vectors[:n], 1):
        pins = expected if i < n else {**expected, signal: got}
        value = "".join("x" if pin is None else str(pin) for pin in pins.values())
        require(lines[i-1] == f"{i} {value}", f"{source} event {i} expected {value}")


def specialized(work, case, graph, target, text, fault):
    top = case.name
    storage = top == "StoredFifo"
    if target in DIRECT:
        (work / "dut.il").write_text(text)
        read = "read_rtlil dut.il"
        inspect = "write_verilog -noattr raw.v"
        source = "raw.v"
    else:
        write_dut(work, text, target)
        read = yosys_read(target) + "; proc"
        inspect = "opt; memory_collect; opt_clean" if storage else "check -assert"
        source = "dut." + target
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top {top}; check -assert; design -save original; "
        f"{inspect}; write_json raw.json; design -load original; "
        f"synth -top {top} -flatten -noabc; check -assert; scc -expect 0; "
        "select -assert-none t:$mem*; write_json mapped.json; write_verilog -noattr mapped.v")
    raw = json.loads((work / "raw.json").read_text())["modules"]
    check_hierarchy(raw, graph, netlist=True)
    check_ports(raw[top], case.inputs, case.outputs)
    if storage:
        bank = raw[graph[top]["queue"]]
        spec = SimpleNamespace(mode="fifo", width=case.params["W"], depth=case.params["D"])
        if target in DIRECT:
            direct(spec, target, bank)
        else:
            require(shape(spec, bank) == 0, "unexpected FIFO read register")
    if target in DIRECT:
        check_language(work, "v", "raw")
    check_language(work, "v", "mapped")
    for item in (source, "mapped.v"):
        if not storage:
            level(work, case, item, fault)
        else:
            dialect = item.split(".")[-1]
            if item != "dut." + dialect:
                (work / ("dut." + dialect)).write_bytes((work / item).read_bytes())
            replay_hw(work, case, dialect, fault)


def replay(work, case, graph, target, text, fault, bits):
    if case.name in ("StoredFifo", "LevelMonitor"):
        specialized(work, case, graph, target, text, fault)
    else:
        hardware(work, SimpleNamespace(GRAPH=graph), case, target, text, fault, bits)
    module = json.loads((work / "mapped.json").read_text())["modules"][case.name]
    check_ports(module, case.inputs, case.outputs)
    cost = logic(module)
    if fault:
        return cost
    if case.name == "LevelMonitor":
        module["cells"] = {n: c for n, c in module["cells"].items() if c["type"] != "$scopeinfo"}
        check_clock(event_case(case), {case.name: module}, target, mapped=True)
    if case.name == "StoredFifo":
        depth = case.params["D"]
        if depth == 1:
            bits -= 2
        elif target != "gates":
            bits += (depth - 1).bit_length()
        require(cost["ready_depth"] == 2, "both reverse paths must remain combinational")
    if case.name == "GrantPair":
        for ready in ("ready_in", "take_a", "take_b"):
            ports = dict(module["ports"], ready_in=module["ports"][ready])
            require(logic(dict(module, ports=ports))["ready_depth"] is None, f"bypass to {ready}")
    require(bits == cost["flops"], f"{case.key} {target} expected {bits} state bits, got {cost}")
    return cost
