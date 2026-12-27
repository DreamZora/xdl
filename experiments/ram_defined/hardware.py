"""Audit both memories before synthesis, then replay every output bit."""
from collections import Counter
import json

from ..stage7a.runner import check_ports
from ..stage8b.hardware.audit import direct, mapped, shape
from ..stage8b.storage.oracle import Case
from ..syntax.verify_rtl import check_language, run, write_dut, yosys_read


def check_raw(case, module, target, initial):
    inputs, outputs = case.ports
    check_ports(module, dict(clk=1, **inputs), outputs)
    if module.get("memories"):
        raise ValueError("uncollected memories")
    cells = module["cells"]
    if target == "gates":
        net = "xdl$seen$0"
        state = module["netnames"][net]
        if state["attributes"].get("init") != "0":
            raise ValueError("read visibility did not start low")
        guard, = [k for k, c in cells.items() if c["type"] == "$_DFFE_PP_"
                  and c["connections"]["Q"] == state["bits"]]
        if cells[guard]["connections"]["C"] != module["ports"]["clk"]["bits"]:
            raise ValueError("wrong power-on state clock")
        if case.top == "ScaleLog":
            words = {name: net["attributes"]["init"] for name, net in module["netnames"].items()
                     if "init" in net["attributes"]}
            expected = {f"xdl$entries${i}": "0" * 8 for i in range(16)}
            if words != expected | {net: "0"}:
                raise ValueError("wrong log image")
            return
        module = module | {"netnames": {n: v for n, v in module["netnames"].items() if n != net}}
    else:
        guard, = [k for k, c in cells.items() if c["type"] == "$mem_v2"
                  and int(c["parameters"]["WIDTH"], 2) == 1]
        if shape(Case("read_now", 1, 1), module | {"cells": {guard: cells[guard]}}, [0]):
            raise ValueError("visibility must be a combinational read")
    # Keep the original port, INIT, bit-cell and state checks for the main RAM.
    data = module | {"cells": {k: v for k, v in cells.items() if k != guard}}
    if case.top == "Ram" and target in ("gates", "rtlil"):
        direct(case, target, data, initial)
    else:
        shape(case, data, initial)


def synthesize(work, case, target, text, initial):
    if target in ("sv", "v"):
        write_dut(work, text, target)
        read = yosys_read(target) + "; proc"
        inspect = "opt; memory_share; memory_collect; opt_clean"
        raw = "dut." + target
    else:
        (work / "dut.il").write_text(text)
        read = "read_rtlil dut.il"
        inspect = "write_verilog -noattr raw.v"
        raw = "raw.v"
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top {case.top}; check -assert; design -save source; "
        f"{inspect}; check -assert; write_json raw.json; design -load source; "
        f"synth -top {case.top} -flatten -noabc; check -assert; scc -expect 0; "
        "select -assert-none t:$mem*; write_json mapped.json; write_verilog -noattr mapped.v")
    if raw == "raw.v":
        check_language(work, "v", "raw")
    check_language(work, "v", "mapped")
    modules = json.loads((work / "raw.json").read_text())["modules"]
    if case.top == "Ram" and set(modules) != {"Ram"}:
        raise ValueError("unexpected RAM hierarchy")
    check_raw(case, modules[case.top], target, initial)
    final = json.loads((work / "mapped.json").read_text())["modules"][case.top]
    inputs, outputs = case.ports
    check_ports(final, dict(clk=1, **inputs), outputs)
    return raw, dict(raw_cells=Counter(c["type"] for c in modules[case.top]["cells"].values()),
                     mapped=mapped(final))
