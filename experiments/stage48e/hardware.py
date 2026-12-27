"""Keep mapped logic intact while avoiding costly vector aliases in VVP."""
import json

from ..baselines.runner import DIRECT, replay_hw
from ..rtl_map.audit import require
from ..stage7a.runner import check_hierarchy, check_ports
from ..stage8a.small import check_cells
from ..stage13.hardware import logic
from ..syntax.verify_rtl import check_language, run, write_dut, yosys_read


def without_aliases(modules):
    return {name: {k: v for k, v in unit.items() if k != "netnames"} for name, unit in modules.items()}


def checked(work, phase):
    def load(name):
        return json.loads((work/(name+".json")).read_bytes())["modules"]

    base = load(phase)
    split = load(phase+"-split")
    require(without_aliases(base) == without_aliases(split), f"{phase}: split changed cells or pins")
    check_language(work, "v", phase)
    return base


def replay(work, case, graph, target, text, fault, bits):
    # Both measurements precede splitnets. The raw split is discarded before synth.
    if target in DIRECT:
        (work/"dut.il").write_text(text)
        read = "read_rtlil dut.il"
    else:
        write_dut(work, text, target)
        read = yosys_read(target) + "; proc"
    top = case.name
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top {top}; check -assert; write_json raw.json; "
        "design -save raw; splitnets; write_json raw-split.json; write_verilog -noattr raw.v; "
        f"design -load raw; synth -top {top} -flatten -noabc; check -assert; scc -expect 0; "
        "write_json mapped.json; splitnets; write_json mapped-split.json; write_verilog -noattr mapped.v",
        timeout=120)
    raw = checked(work, "raw")
    check_hierarchy(raw, graph, netlist=True)
    check_ports(raw[top], case.inputs, case.outputs)
    if target in DIRECT:
        primitives = [cell for unit in raw.values() for cell in unit["cells"].values()
                      if cell["type"] not in raw]
        check_cells(target, [cell["type"] for cell in primitives])
        if target == "gates":
            require(all(len(pin) == 1 for c in primitives for pin in c["connections"].values()),
                    "multi-bit gate pin")
        (work/"dut.v").write_bytes((work/"raw.v").read_bytes())
    mapped = checked(work, "mapped")[top]
    check_ports(mapped, case.inputs, case.outputs)
    cost = logic(mapped)
    require(cost["flops"] == bits, f"{case.key} {target} expected {bits} state bits, got {cost}")
    replay_hw(work, case, "v" if target in DIRECT else target, fault)
    (work/"dut.v").write_bytes((work/"mapped.v").read_bytes())
    replay_hw(work, case, "v", fault)
    return cost
