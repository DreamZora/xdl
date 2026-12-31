"""Replay the independent bus and retirement schedule on RTL and generic cells."""
import json
import re
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace

from ...stage7a.runner import check_hierarchy, check_ports, invoke, success
from ...syntax.check import packed, simulate
from ...syntax.verify_rtl import ToolFailure, run, write_dut, yosys_read
from .oracle import GRAPH, INPUTS, OUTPUTS

DOMAIN = SimpleNamespace(clock="clk", reset="rst", edge="rising", active_high=True,
                         async_sync=False)
PORTS = SimpleNamespace(name="Core32", inputs=dict(clk=1, **INPUTS), outputs=OUTPUTS,
                        latch=None, domains={"default": DOMAIN})


def check(work, command, rows, target, fault=None):
    rtl = success(invoke(work, command, "--emit", target))
    for name in GRAPH:
        header = rf"^module {name}\( +// xumi:(?:[^:\n]*/)?{name}\.xum:(\d+):(\d+)$"
        match = re.search(header, rtl, re.M)
        if not match:
            raise ValueError(f"{target}: missing Xumi location for {name}")
        line, column = map(int, match.groups())
        source = (work / f"{name}.xum").read_text().splitlines()
        if not (1 <= line <= len(source) and column > 0 and
                source[line-1][column-1:].startswith(name)):
            raise ValueError(f"{target}: wrong source location {name}.xum:{line}:{column}")
    # Use different working files for the RTL, its synthesized replacement
    # and the deliberately faulty variants. Keep only the accepted designs.
    with TemporaryDirectory(dir=work) as tmp:
        result = _simulate(Path(tmp), rtl, rows, target, fault)
        if not fault:
            out = work / "artifacts"
            out.mkdir(exist_ok=True)
            (out / f"Core32.{target}").write_text(rtl)
            (out / f"Core32.{target}.netlist.v").write_bytes((Path(tmp) / "netlist.v").read_bytes())
        return result


def _simulate(work, rtl, rows, target, fault):
    write_dut(work, rtl, target)

    # The packed bench reserves a complete pre-edge word even on the initial
    # reset edge. Its comparator skips only this uninitialized observation.
    inputs, after, _ = rows[0]
    vectors = [(inputs, after, dict.fromkeys(OUTPUTS, 0)), *rows[1:]]
    try:
        simulate(work, PORTS, vectors, target)
    except ToolFailure as exc:
        if not fault or exc.tool != "vvp" or exc.code != 1:
            raise
        sample, signal = fault
        stimulus, expected, _ = vectors[sample-1]
        want = expected[signal]
        width = OUTPUTS[signal]
        marker = (rf"sample {sample}: {signal}=([01]{{{width}}}) "
                  rf"expected_{signal}={want:0{width}b} inputs={packed(INPUTS, stimulus)}$")
        match = re.search(marker, str(exc), re.M)
        if not match or int(match[1], 2) == want:
            raise
        return dict(sample=sample, signal=signal, expected=want, actual=int(match[1], 2))
    if fault:
        raise ValueError(f"{target}: undetected mutation {fault}")

    run(work, "yosys", "-q", "-p",
        f"{yosys_read(target)}; hierarchy -check -top Core32; proc; check -assert; "
        "write_json hierarchy.json; synth -top Core32 -flatten -noabc; check -assert; "
        "scc -expect 0; write_json cells.json; write_verilog -noattr netlist.v")
    modules = json.loads((work / "hierarchy.json").read_text())["modules"]
    check_hierarchy(modules, GRAPH, netlist=True)
    check_ports(modules["Core32"], PORTS.inputs, PORTS.outputs)
    top = json.loads((work / "cells.json").read_text())["modules"]["Core32"]
    check_ports(top, PORTS.inputs, PORTS.outputs)
    cells = [cell["type"] for cell in top["cells"].values()]
    if any("LATCH" in kind for kind in cells):
        raise ValueError(f"{target}: unexpected latch")
    write_dut(work, (work / "netlist.v").read_text(), "v")
    simulate(work, PORTS, vectors, "v")
    return dict(rtl_bytes=len(rtl.encode()), cells=len(cells),
                flip_flops=sum("DFF" in kind for kind in cells))
