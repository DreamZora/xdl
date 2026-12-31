"""Observe cells and replay both sides of synthesis in separate Yosys processes."""

from concurrent.futures import ThreadPoolExecutor
import json
from shutil import copyfile
from types import SimpleNamespace

from xumi_tools.resources.synthesis import mapped_counts
from ..baselines.runner import replay_hw
from ..stage7a.runner import check_hierarchy, check_ports, invoke, success
from ..stage8a.tracking import DIRECT, FORMATS
from ..syntax.verify_rtl import check_language, run, write_dut, yosys_read
from .models import FAULTS, LEAVES, SPEC, digest
from .tracking import inspect


def verify_output(work, key, case, target, text, bits, fault):
    work.mkdir()
    top = case.name
    if target in DIRECT:
        (work / "dut.il").write_text(text)
        read = "read_rtlil dut.il"
    else:
        write_dut(work, text, target)
        read = yosys_read(target)
    start = f"{read}; hierarchy -check -top {top}; "
    run(work, "yosys", "-q", "-p", start + "proc; check -assert; write_json raw.json; "
        "write_verilog -noattr raw.v", timeout=120)
    raw = json.loads((work / "raw.json").read_text())["modules"]
    check_hierarchy(raw, SPEC[key].GRAPH, netlist=True)
    check_ports(raw[top], case.inputs, case.outputs)

    def registers(name):
        return sum(registers(c["type"]) if c["type"] in raw else len(c["connections"].get("Q", []))
                   for c in raw[name]["cells"].values())

    if registers(top) != bits:
        raise ValueError(f"{target}: unexpected pre-synthesis state width")
    if target == "gates" and any(len(pin) != 1 for mod in raw.values()
                                 for c in mod["cells"].values() if c["type"] not in raw
                                 for pin in c["connections"].values()):
        raise ValueError("multi-bit primitive pin in gates")
    if target in DIRECT:
        check_language(work, "v", "raw")
        copyfile(work / "raw.v", work / "dut.v")
    replay_hw(work, case, "v" if target in DIRECT else target, fault)
    # Keep write_json and related inspection passes out of the synthesis process.
    run(work, "yosys", "-q", "-p", start + f"synth -top {top} -flatten -noabc; "
        "check -assert; scc -expect 0; write_json mapped.json; write_verilog -noattr mapped.v",
        timeout=120)
    modules = json.loads((work / "mapped.json").read_text())["modules"]
    if set(modules) != {top}:
        raise ValueError("expected a single flattened module")
    check_ports(modules[top], case.inputs, case.outputs)
    cells = mapped_counts(modules[top]["cells"], {"state_bits": bits})
    if cells["latches"]:
        raise ValueError(f"{target}: unexpected latch")
    check_language(work, "v", "mapped")
    copyfile(work / "mapped.v", work / "dut.v")
    replay_hw(work, case, "v", fault)
    return dict(sha256=digest(text.encode()), bytes=len(text.encode()),
                raw=len(case.vectors), mapped=len(case.vectors), **cells)


def replay(work, key, case, command, bad, jobs):
    fault = FAULTS[key] if bad else None
    if fault:
        case = SimpleNamespace(**(vars(case) | {"vectors": case.vectors[:fault[0]]}))
    outputs = {t: success(invoke(work, command, "--emit", t, timeout=120)) for t in FORMATS}
    source_map = inspect(work, command, SPEC[key], outputs)
    # Standalone SV for the explicit vs candidate combinational miter.
    (work / "whole.sv").write_text(outputs["sv"])

    def one(t):
        return verify_output(work / t, key, case, t, outputs[t], source_map["state_bits"], fault)

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        return dict(mapping=source_map, outputs=dict(zip(FORMATS, pool.map(one, FORMATS))))


def equivalence(work, key):
    """Prove all binary inputs of each changed combinational module in the SV outputs."""
    result = []
    for name in LEAVES[key]:
        if name == "Cordic":
            continue  # Stateful parent is checked through the cycle model.
        read = f"hierarchy -check -top {name}; proc; opt; "
        run(work, "yosys", "-q", "-p",
            "read_verilog -sv ../explicit/whole.sv; " + read +
            f"rename {name} orig; design -stash old; read_verilog -sv whole.sv; " + read +
            f"design -copy-from old orig; miter -equiv -flatten orig {name} pair; "
            "hierarchy -top pair; opt; sat -verify -prove trigger 0 -set-def-inputs", timeout=120)
        result.append(name)
    return result
