"""Each pre-export, synthesis and SAT proof runs in its own Yosys process."""

from collections import Counter
from functools import cache
import json
from pathlib import Path

from ..baselines.runner import DIRECT, FORMATS, replay_hw
from ..rtl_map.audit import require
from ..stage7a.runner import check_hierarchy, check_ports
from ..stage13.hardware import logic
from ..stage22.project import graph
from ..syntax.verify_rtl import check_language, run, write_dut, yosys_read

REFERENCE = Path(__file__).with_name("reference.v")
SYNTH = "synth -flatten -top MaskedPick -noabc; check -assert; scc -expect 0"


def proof(work, width, read, counterexample):
    # SAT works directly on the emitted artifact, and separately on the synthesized IL.
    # Use a known failing assignment for mutations to check the exact replayed trigger.
    expected = "model found: FAIL!" if counterexample else "no model found: SUCCESS!"
    settings = f"-set in_prior 0 -set in_mask 3 -set in_replacement {width}'b{'1'*width}" if counterexample else ""
    script = (
        f"{read}; hierarchy -check -top MaskedPick; proc; flatten; check -assert; "
        f"read_verilog reference.v; chparam -set W {width} Scan; proc; "
        "miter -equiv -flatten Scan MaskedPick Check; hierarchy -check -top Check; "
        "opt_clean; check -assert; "
        f"sat -timeout 30 {settings} -prove trigger 0 -show-inputs Check"
    )
    answer = run(work, "yosys", "-Q", "-T", "-p", script, timeout=60)
    require("SAT proof finished - " + expected in answer, "unconfirmed proof: " + answer[-900:])
    return "witness" if counterexample else "proved"


def summarize(module):
    """Check the longest chain also reaches an output and identify which one."""
    cost = logic(module)
    require(not cost["flops"], f"unexpected state {cost}")
    cells = [c for c in module["cells"].values() if c["type"] != "$scopeinfo"]
    cost["kinds"] = Counter(cell["type"] for cell in cells)
    drivers = {cell["connections"]["Y"][0]: cell["connections"] for cell in cells}

    @cache
    def depth(bit):
        if bit not in drivers:
            return 0
        return 1 + max(depth(pins[0]) for name, pins in drivers[bit].items() if name != "Y")

    cost["pins"] = {pin: max(map(depth, port["bits"])) for pin, port in module["ports"].items()
                    if port["direction"] == "output"}
    require(max(cost["pins"].values()) == cost["depth"], "longest mapped chain is dead logic")
    return cost


def measure(work, target, text, case, fault):
    if target in DIRECT:
        (work / "dut.il").write_text(text)
        read = "read_rtlil dut.il"
    else:
        write_dut(work, text, target)
        read = yosys_read(target)

    # This process does not write JSON or Verilog before synthesis (F27).
    run(work, "yosys", "-q", "-p", f"{read}; {SYNTH}; write_json mapped.json; "
        "write_rtlil mapped.il; write_verilog -noattr mapped.v", timeout=90)
    units = json.loads((work / "mapped.json").read_text())["modules"]
    require(set(units) == {case.name}, "incomplete flatten")
    mapped = units[case.name]
    check_ports(mapped, case.inputs, case.outputs)
    cost = summarize(mapped)

    run(work, "yosys", "-q", "-p", f"{read}; hierarchy -check -top {case.name}; proc; "
        "check -assert; write_json raw.json; write_verilog -noattr raw.v")
    modules = json.loads((work / "raw.json").read_text())["modules"]
    check_hierarchy(modules, graph(case, "group"), netlist=True)
    check_ports(modules[case.name], case.inputs, case.outputs)
    for unit in modules.values():
        require(not unit.get("memories") and
                not any("Q" in cell["connections"] for cell in unit["cells"].values()), "state before synthesis")

    (work / "reference.v").write_bytes(REFERENCE.read_bytes())
    for stage, source in (("raw", read), ("mapped", "read_rtlil mapped.il")):
        if stage == "raw" and target not in DIRECT:
            replay_hw(work, case, target, fault)
        else:
            check_language(work, "v", stage)
            (work / "dut.v").write_bytes((work / (stage + ".v")).read_bytes())
            replay_hw(work, case, "v", fault)
        cost[stage] = proof(work, case.params["W"], source, fault)
    return cost
