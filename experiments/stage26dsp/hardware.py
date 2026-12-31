"""Check the actual specialized modules, then flatten and replay every output pin."""

import json
from types import SimpleNamespace

from ..stage7a.runner import check_hierarchy, check_ports, invoke, success
from ..stage7d.measure import digest
from ..stage8a.small import ALLOWED
from ..stage8b.hardware.audit import mapped, module_for
from ..stage8b.hardware.runner import replay
from ..syntax.verify_rtl import check_language, run, write_dut, yosys_read
from ..window.hardware import audit_banks, audit_gates, placement


def hardware(work, command, data, graph, target, mapping, fault):
    expected = data.faults[fault][3] if fault else None
    case = data.case
    top = case.top
    text = success(invoke(work, command, "--emit", target))
    if target in ALLOWED:
        (work / "dut.il").write_text(text)
        read, inspect, artifact = "read_rtlil dut.il", "write_verilog -noattr raw.v", "raw.v"
    else:
        write_dut(work, text, target)
        read, inspect = yosys_read(target), "proc; write_json ports.json; opt; memory_share; memory_collect; opt_clean"
        artifact = f"dut.{target}"
    source = work / ("dut.il" if target in ALLOWED else artifact)
    if digest(source) != mapping["outputs"][target]["sha256"]:
        raise ValueError(f"stale {target} map")
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top {top}; design -save original; "
        f"{inspect}; check -assert; write_json raw.json; design -load original; "
        f"synth -top {top} -flatten -noabc; check -assert; scc -expect 0; "
        "select -assert-none t:$mem*; write_json mapped.json; write_verilog -noattr mapped.v")
    raw = json.loads((work / "raw.json").read_bytes())["modules"]
    # The doubled-horizontal fault leaves the north/south centers unused.
    # Check every original binding before opt and the precise removal after.
    optimized_out = []
    if target in ("sv", "v"):
        check_hierarchy(json.loads((work / "ports.json").read_bytes())["modules"], graph, netlist=True)
        if fault == "gradient":
            optimized_out = ["n", "s"]
            graph = graph | {top: {k: v for k, v in graph[top].items() if k not in optimized_out}}
    check_hierarchy(raw, graph, netlist=True)
    check_ports(raw[top], dict(clk=1, **case.ports[0]), case.ports[1])
    if data.name == "video":
        window = SimpleNamespace(top=graph[top]["window"], width=7, bits=8)
        file = next(p for p in mapping["sources"] if p.endswith("Window.xum"))
        placement((work / file).read_text(), text, window, target, mapping)
        (audit_gates if target == "gates" else audit_banks)(window, raw[window.top])
    if target in ALLOWED:
        check_language(work, "v", "raw")
        extra = {"$_DFFE_PP_"} if target == "gates" else {"$mem_v2"}
        kinds = {cell["type"] for m in raw.values() for cell in m["cells"].values()}
        unexpected = kinds - raw.keys() - ALLOWED[target] - extra
        if unexpected:
            raise ValueError(f"unexpected {target} cells {unexpected}")
    check_language(work, "v", "mapped")
    flat = module_for(case, json.loads((work / "mapped.json").read_bytes())["modules"])
    cells = {k: c for k, c in flat["cells"].items() if c["type"] != "$scopeinfo"}
    circuit = mapped(flat | dict(cells=cells))
    # Reproduce the entire prefix through the first divergent edge on faults.
    rows = data.rows[:expected[0]] if expected else data.rows
    replay(work, case, rows, artifact, expected)
    if optimized_out:
        circuit["optimized_out"] = optimized_out
    return dict(samples=len(rows), bytes=source.stat().st_size, sha256=digest(source), **circuit)
