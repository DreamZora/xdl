"""Audit both memories before synthesis, then replay every output bit."""
from collections import Counter
import json

from ..round3.scaling import ports
from ..round3.scaling.hardware import compare
from ..stage5.runner import edit
from ..stage7a.runner import check_ports
from ..stage8b.hardware.audit import direct, flops, mapped, shape
from ..stage8b.storage.oracle import Case
from ..stage8b.system_hw.bench import bench
from ..syntax.check import packed
from ..syntax.verify_rtl import check_language, run, write_dut, yosys_read


def check_raw(case, module, target, initial):
    inputs, outputs = case.ports
    check_ports(module, dict(clk=1, **inputs), outputs)
    if module.get("memories"):
        raise ValueError("uncollected memories")
    cells = module["cells"]
    if target == "gates":
        net = "xumi$seen$0"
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
            expected = {f"xumi$entries${i}": "0" * 8 for i in range(16)}
            if words != expected | {net: "0"}:
                raise ValueError("wrong log image")
            lanes = [bit for name in words for bit in module["netnames"][name]["bits"]]
            flops = [c["connections"]["Q"][0] for c in cells.values() if c["type"] == "$_DFFE_PP_"]
            if len(set(lanes)) != 129 or Counter(lanes) != Counter(flops):
                raise ValueError("log image does not cover all enabled storage")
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


def check_log_ports(work, target):
    """Retain the original before-sharing checks alongside the new visibility bit."""
    modules = json.loads((work / "ports.json").read_text())["modules"]
    if set(modules) != {"ScaleLog", "Strip$W$4"}:
        raise ValueError("wrong log hierarchy")
    cells = [c for m in modules.values() for c in m["cells"].values()]
    memories = sorted(tuple(int(c["parameters"][key], 2)
                            for key in ("SIZE", "WIDTH", "RD_PORTS", "WR_PORTS"))
                      for c in cells if c["type"] == "$mem_v2")
    writes = 8 if target in ("sv", "v") else 1
    expected = [] if target == "gates" else [(1, 1, 1, 1), (16, 8, 1, writes)]
    if memories != expected or flops(cells) != (179 if target == "gates" else 50):
        raise ValueError(f"wrong storage before sharing: {memories}, {flops(cells)} FFs")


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
    ports_check = ""
    if case.top == "ScaleLog":
        ports_check = "opt_clean; memory_collect; write_json ports.json; design -load source;"
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top {case.top}; check -assert; design -save source; "
        f"{ports_check} "
        f"{inspect}; check -assert; write_json raw.json; design -load source; "
        f"synth -top {case.top} -flatten -noabc; check -assert; scc -expect 0; "
        "select -assert-none t:$mem*; write_json mapped.json; write_verilog -noattr mapped.v")
    if raw == "raw.v":
        check_language(work, "v", "raw")
    check_language(work, "v", "mapped")
    modules = json.loads((work / "raw.json").read_text())["modules"]
    if case.top == "Ram" and set(modules) != {"Ram"}:
        raise ValueError("unexpected RAM hierarchy")
    if case.top == "ScaleLog":
        check_log_ports(work, target)
    check_raw(case, modules[case.top], target, initial)
    final = json.loads((work / "mapped.json").read_text())["modules"][case.top]
    inputs, outputs = case.ports
    check_ports(final, dict(clk=1, **inputs), outputs)
    # Flattening the one Strip child can leave scope metadata without pins.
    if case.top == "ScaleLog":
        meta = [k for k, c in final["cells"].items() if c["type"] == "$scopeinfo"]
        if len(meta) > 1 or any(final["cells"][k]["connections"] for k in meta):
            raise ValueError("unexpected scope metadata")
        for k in meta:
            del final["cells"][k]
    return raw, dict(raw_cells=Counter(c["type"] for c in modules[case.top]["cells"].values()),
                     mapped=mapped(final))


def replay_log(work, rows, raw, reference=None):
    """The hierarchy has a port named data. Use the packed multi-port bench."""
    io = ports(4, True)
    inputs, text = bench(io, len(rows))
    # The powered-up log now specifies history even before the first reset edge.
    (work / "tb.v").write_text(edit(text, "if (i > 0) $display", "$display"))
    (work / "pins.bin").write_text("".join(packed(inputs, r["inputs"]) + "\n" for r in rows))
    for path in (raw, "mapped.v"):
        mode = "-g2012" if path.endswith(".sv") else "-g2001"
        run(work, "iverilog", mode, "-s", "tb", "-o", "sim", path, "tb.v")
        actual = run(work, "vvp", "sim")
        diff = compare(io, rows, actual)
        if diff:
            raise ValueError(f"{path}: {diff}")
        if reference is not None:
            diff = compare(io, reference, actual)
            if diff != (4, "after", "history", "00001111", "00000111"):
                raise ValueError(f"{path}: wrong first lost-lane difference {diff}")
