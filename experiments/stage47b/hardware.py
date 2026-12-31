"""Keep inspection and synthesis in separate Yosys processes (F27)."""
from hashlib import sha256
import json

from xumi_tools.resources.synthesis import mapped_counts
from ..baselines.runner import DIRECT, check_cells, replay_hw
from ..stage7a.runner import check_hierarchy, check_ports
from ..syntax.verify_rtl import check_language, run, write_dut, yosys_read


def hardware(work, spec, fixture, target, text, bits):
    work.mkdir()
    top = fixture.name
    if target in DIRECT:
        (work / "dut.il").write_text(text)
        read = "read_rtlil dut.il"
    else:
        write_dut(work, text, target)
        read = yosys_read(target)
    start = f"{read}; hierarchy -check -top {top}; "
    inspect = start if target in DIRECT else start + "proc; "
    run(work, "yosys", "-q", "-p", inspect + "check -assert; write_json raw.json; "
        "write_verilog -noattr raw.v", timeout=120)
    raw = json.loads((work / "raw.json").read_text())["modules"]
    check_hierarchy(raw, spec.GRAPH, netlist=True)
    check_ports(raw[top], fixture.inputs, fixture.outputs)

    def registers(name):
        return sum(registers(c["type"]) if c["type"] in raw else len(c["connections"].get("Q", []))
                   for c in raw[name]["cells"].values())

    if registers(top) != bits:
        raise ValueError(f"{top} {target}: expected {bits} register bits")
    if target in DIRECT:
        primitive = [cell for mod in raw.values() for cell in mod["cells"].values() if cell["type"] not in raw]
        check_cells(target, [c["type"] for c in primitive])
        if target == "gates" and any(len(pin) != 1 for c in primitive for pin in c["connections"].values()):
            raise ValueError("multi-bit primitive in gates")
        check_language(work, "v", "raw")
        (work / "dut.v").write_bytes((work / "raw.v").read_bytes())
    replay_hw(work, fixture, "v" if target in DIRECT else target, None)

    run(work, "yosys", "-q", "-p", start + f"synth -top {top} -flatten -noabc; "
        "check -assert; scc -expect 0; write_json mapped.json; write_verilog -noattr mapped.v", timeout=120)
    mapped = json.loads((work / "mapped.json").read_text())["modules"]
    if set(mapped) != {top}:
        raise ValueError(f"expected flattened {top}")
    check_ports(mapped[top], fixture.inputs, fixture.outputs)
    cost = mapped_counts(mapped[top]["cells"], dict(state_bits=bits))
    if cost["latches"]:
        raise ValueError("unexpected latch")
    check_language(work, "v", "mapped")
    (work / "dut.v").write_bytes((work / "mapped.v").read_bytes())
    replay_hw(work, fixture, "v", None)
    return dict(sha256=sha256(text.encode()).hexdigest(), bytes=len(text.encode()),
                flops=cost["flops"], combinational=cost["comb_cells"])
