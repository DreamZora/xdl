"""Count mapped cells in a fresh Yosys run, apart from observing raw structure."""
from hashlib import sha256
import json

from ..baselines.runner import replay_hw
from ..rtl_map.audit import require
from ..stage7a.runner import check_ports
from ..stage8a.tracking import DIRECT
from ..stage13.hardware import logic
from ..syntax.verify_rtl import check_language, run, write_dut, yosys_read


def trial(work, design, target, text, native, fault):
    work.mkdir()
    if target in DIRECT:
        (work / "dut.il").write_text(text)
        read = "read_rtlil dut.il"
    else:
        write_dut(work, text, target)
        read = yosys_read(target)
    start = read + "; hierarchy -check -top Ledger; "
    run(work, "yosys", "-qp", start + "proc; check -assert; write_json raw.json; "
        "write_verilog -noattr raw.v")
    run(work, "yosys", "-qp", start + "synth -top Ledger -flatten -noabc; check -assert; "
        "scc -expect 0; write_json mapped.json; write_verilog -noattr mapped.v")
    raw = json.loads((work / "raw.json").read_bytes())["modules"]
    mapped = json.loads((work / "mapped.json").read_bytes())["modules"]["Ledger"]
    for module in (raw["Ledger"], mapped):
        check_ports(module, design.inputs, design.outputs)
    primitive = [cell for module in raw.values() for cell in module["cells"].values()
                 if cell["type"] not in raw]
    if target == "gates":
        require(all(len(pin) == 1 for cell in primitive for pin in cell["connections"].values()),
                "wide gate pin")
    state = sum(len(c["connections"].get("Q", ())) for c in primitive)
    require(state == design.state_bits, f"declared state {state} differs")
    products = []
    for cell in primitive:
        if cell["type"] == "$mul":
            param = cell["parameters"]
            products.append([int(param[key], 2) for key in
                             ("A_WIDTH", "B_WIDTH", "Y_WIDTH", "A_SIGNED", "B_SIGNED")])
    if native and target == "rtlil" and not fault:
        a, b = design.params.values()
        require(sorted(products) == [[a, b, a+b, i, i] for i in (0, 1)], "wrong product cell")
    cost = logic(mapped)
    if target in DIRECT:
        check_language(work, "v", "raw")
        (work / "dut.v").write_bytes((work / "raw.v").read_bytes())
    replay_hw(work, design, "v" if target in DIRECT else target, fault)
    check_language(work, "v", "mapped")
    (work / "dut.v").write_bytes((work / "mapped.v").read_bytes())
    replay_hw(work, design, "v", fault)
    return dict(sha256=sha256(text.encode()).hexdigest(), bytes=len(text.encode()),
                products=sorted(products), raw_state=state, **cost)
