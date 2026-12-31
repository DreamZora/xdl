"""Replay a one-outstanding request/response device and inject interface faults."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text, verify_trace
from ..stage7a.runner import check_hierarchy, check_ports, invoke, success
from ..syntax.check import simulate
from ..syntax.verify_rtl import ROOT, ToolFailure, run, write_dut, yosys_read
from .oracle import FAULTS, INPUTS, OUTPUTS, vectors

TOP = "LocalBus.xdl"
LEAF = "LocalDevice.xdl"
GRAPH = {"LocalBus": {"device": "LocalDevice"}, "LocalDevice": {}}
DOMAIN = SimpleNamespace(reset="rst", clock="clk", edge="rising", active_high=True,
                         async_sync=False)
PORTS = SimpleNamespace(name="LocalBus", inputs=dict(clk=1, **INPUTS), outputs=OUTPUTS,
                        latch=None, domains={"default": DOMAIN})
MUTATIONS = {
    "wrong_payload": (TOP, "wdata = wdata", "wdata = addr", "image"),
    "repeated_accept": (TOP, "commit_en = take", "commit_en = req_valid", "image"),
    "missed_clear": (LEAF, "clear ? Bytes.zero :", "clear ? data :", "image"),
    "hidden_error": (TOP, "pending & reply.error", "0", "rsp_error"),
}
INVALID = {
    "direction": ("write_en = write_en", "error = write_en", "E_PORT", "no input error"),
    "missing": ("size_code = size_code,", "", "E_PORT", "missing inputs"),
    "width": ("strb = strb", "strb = size_code", "E_TYPE", "expected Uint(4), got Uint(2)"),
}


def rtl_check(work, command, rows, target, fault=None, signal=None):
    source = success(invoke(work, command, "--emit", target))
    write_dut(work, source, target)
    try:
        simulate(work, PORTS, rows, target)
    except ToolFailure as exc:
        if (fault and exc.tool == "vvp" and exc.code == 1 and
                f"sample {FAULTS[fault]}: {signal}=" in str(exc) and
                f"expected_{signal}=" in str(exc)):
            return
        raise
    if fault:
        raise ValueError(f"{target}: undetected {fault}")
    run(work, "yosys", "-q", "-p",
        f"{yosys_read(target)}; hierarchy -check -top LocalBus; proc; check -assert; "
        "write_json hierarchy.json; synth -top LocalBus -flatten -noabc; check -assert; "
        "scc -expect 0; write_json cells.json; write_verilog -noattr netlist.v")
    modules = json.loads((work / "hierarchy.json").read_text())["modules"]
    check_hierarchy(modules, GRAPH, netlist=True)
    check_ports(modules["LocalBus"], PORTS.inputs, PORTS.outputs)
    cells = json.loads((work / "cells.json").read_text())["modules"]["LocalBus"]["cells"]
    write_dut(work, (work / "netlist.v").read_text(), "v")
    simulate(work, PORTS, rows, "v")
    return dict(rtl_bytes=len(source.encode()), cells=len(cells),
                flip_flops=sum("DFF" in c["type"] for c in cells.values()))


def replay(work, compiler):
    sources = {name: (ROOT / "examples/local_bus" / name).read_text() for name in (TOP, LEAF)}
    for name, text in sources.items():
        (work / name).write_text(text)
    command = [compiler, TOP, "--lib", LEAF]
    case = SimpleNamespace(vectors=list(vectors()))
    payload = vectors_text(case)
    (work / "vectors.jsonl").write_text(payload)
    verify_trace(case, success(invoke(work, command, "--sim", "vectors.jsonl")))
    modules = json.loads(success(invoke(work, command, "--emit", "ir")))["definitions"]
    check_hierarchy(modules, GRAPH)
    report = dict(samples=len(case.vectors), vectors_sha256=sha256(payload.encode()).hexdigest(),
                  nodes={name: len(m["nodes"]) for name, m in modules.items()},
                  sources={name: sha256(text.encode()).hexdigest() for name, text in sources.items()},
                  versions=[run(work, *cmd).splitlines()[0] for cmd in
                            ((compiler, "--version"), ("iverilog", "-V"), ("yosys", "-V"))],
                  compiler_sha256=sha256(compiler.read_bytes()).hexdigest())
    report["rtl"] = {target: rtl_check(work, command, case.vectors, target)
                     for target in ("sv", "v")}
    report["faults"] = {}
    for name, (path, old, new, signal) in MUTATIONS.items():
        (work / path).write_text(edit(sources[path], old, new))
        bad = invoke(work, command, "--sim", "vectors.jsonl")
        marker = f"E_MISMATCH: sample {FAULTS[name]} phase=after signal={signal} "
        if (bad.returncode != 1 or len(bad.stdout.splitlines()) != FAULTS[name]-1
                or not re.match(r"LocalBus\.xdl:\d+:\d+: " + marker, bad.stderr)):
            raise ValueError(f"{name}: expected {marker}, got {bad.stderr}")
        for target in ("sv", "v"):
            rtl_check(work, command, case.vectors, target, name, signal)
        report["faults"][name] = bad.stderr.strip()
        (work / path).write_text(sources[path])
    report["invalid"] = {}
    for name, (old, new, code, reason) in INVALID.items():
        (work / TOP).write_text(edit(sources[TOP], old, new))
        bad = invoke(work, command, "--emit", "ir")
        if (bad.returncode != 1 or bad.stdout or code not in bad.stderr or reason not in bad.stderr
                or "LocalBus.device" not in bad.stderr or "LocalDevice.xdl:" not in bad.stderr):
            raise ValueError(f"{name}: wrong diagnostic: {bad.stderr}")
        report["invalid"][name] = bad.stderr.strip()
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        result = replay(Path(tmp), args.compiler.resolve(strict=True))
    summary = json.dumps(result, indent=2, sort_keys=True)
    if args.json:
        args.json.write_text(summary + "\n")
    print(summary)
