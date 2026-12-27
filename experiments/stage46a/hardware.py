"""Four emissions, independent replay before and after the same generic synthesis."""
import json
from types import SimpleNamespace

from ..baselines.runner import DIRECT, FORMATS, replay_hw
from ..rtl_map.audit import require
from ..stage7a.runner import check_hierarchy, check_ports, invoke, success
from ..stage8b.hardware.audit import flops, shape
from ..stage13.hardware import logic
from ..syntax.check import simulate
from ..syntax.verify_rtl import ToolFailure, check_language, run, write_dut, yosys_read


def replay(work, case, dialect, fault):
    if not fault or fault[-1] is not None:
        replay_hw(work, case, dialect, fault)
        return
    # The wrong collision mode reads an unwritten cell on the first push.
    try:
        simulate(work, case, case.vectors, dialect)
    except ToolFailure as exc:
        if exc.tool == "vvp" and "sample 2: data_out=x expected_data_out=1 inputs=" in str(exc):
            return
        raise
    raise ValueError("undetected read-before-write")


def storage(modules, graph, case, target):
    banks = [v for v in graph[case.name].values() if "Fifo$W$" in v]
    if not banks:
        return
    name, = banks
    _, w, _, d = name.rsplit("$", 3)
    spec = SimpleNamespace(width=int(w), depth=int(d))
    bank = modules[name]
    sync = "XSyncFifo" in name
    bits = spec.width * spec.depth
    if target == "gates":
        ram = [c for c in bank["cells"].values() if c["type"] == "$_DFFE_PP_"]
        require(len(ram) == bits, "wrong amount of gate-level RAM")
        require(all(c["connections"]["C"] == bank["ports"]["clk"]["bits"] for c in ram),
                "RAM clock mismatch")
    else:
        require(shape(spec, bank) == 0, "expected separate read register")
    if target in DIRECT:
        expected = spec.depth.bit_length() + 2*max(1, (spec.depth-1).bit_length())
        expected += spec.width if sync else 0
        expected += bits if target == "gates" else 0
        require(flops(bank["cells"].values()) == expected, f"{name}: unexpected state")


def measure(work, case, graph, target, text, fault):
    if target in DIRECT:
        (work / "dut.il").write_text(text)
        read = "read_rtlil dut.il"
        raw = "write_verilog -noattr dut.v"
        dialect = "v"
    else:
        write_dut(work, text, target)
        read = yosys_read(target) + "; proc"
        raw = "memory_collect; opt_clean"
        dialect = target
    top = case.name
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top {top}; check -assert; design -save original; "
        f"{raw}; write_json raw.json; design -load original; "
        f"synth -top {top} -flatten -noabc; check -assert; scc -expect 0; "
        "select -assert-none t:$mem*; write_json mapped.json; write_verilog -noattr mapped.v")
    modules = json.loads((work / "raw.json").read_text())["modules"]
    check_hierarchy(modules, graph, netlist=True)
    check_ports(modules[top], case.inputs, case.outputs)
    if not fault:
        storage(modules, graph, case, target)
    if target in DIRECT:
        check_language(work, dialect)
    replay(work, case, dialect, fault)
    check_language(work, "v", "mapped")
    (work / "dut.v").write_bytes((work / "mapped.v").read_bytes())
    replay(work, case, "v", fault)
    mapped = json.loads((work / "mapped.json").read_text())["modules"][top]
    check_ports(mapped, case.inputs, case.outputs)
    if fault:
        return list(fault)
    # The stage 13 reverse-depth probe uses the ready_in / ready_out pin pair.
    if "ready_in" not in mapped["ports"]:
        mapped = dict(mapped, ports={k: v for k, v in mapped["ports"].items() if k != "ready_out"})
    cost = logic(mapped)
    if graph[top].get("unit", "").startswith("std$queues$$XSkid$"):
        require(cost["ready_depth"] is None, "skid reverse bypass")
    return cost


def hardware(work, cmd, case, graph, fault):
    outputs = {}
    verify = ["--verify-map", "map.json"]
    for target in FORMATS:
        text = success(invoke(work, cmd, "--emit", target))
        path = "actual." + target
        (work / path).write_text(text)
        verify.extend(["--verify-" + target, path])
        outputs[target] = text
    success(invoke(work, cmd, *verify))
    return {target: measure(work, case, graph, target, text, fault)
            for target, text in outputs.items()}
