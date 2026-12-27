"""Materialize an R4c MCU with the machine-mode CPU and visible trap state."""
import argparse
from pathlib import Path

from ..interconnect.generate import EXAMPLES, FORWARD, REVERSE, TRACE, instance, ports
from ..mcu import generate, replay, system
from . import local

PROFILES = ("traps", "moved", "poll")
OBSERVE = TRACE | dict(trap=1, csr_read=1, csr_write=1, mstatus=32, mtvec=32,
                       mscratch=32, mepc=32, mcause=32, mtval=32)


def axi_wrapper(*, processor="MachineCore32", observe=OBSERVE, core_inputs=None):
    """Connect the same split-phase core port to the R4a master bridge."""
    return core_wrapper("CoreAxi", processor, "AxiBridge", FORWARD, REVERSE, observe, core_inputs)


def core_wrapper(name, processor, adapter, request, response, observe, core_inputs):
    """Wire the unchanged processor port to the specified transaction adapter."""
    cpu = {p: "bridge."+p for p in ("req_ready", "rsp_valid", "rsp_error")}
    cpu["rdata"] = "bridge.rsp_data"
    bridge = {p: "cpu."+p for p in ("req_valid", "fetch", "addr", "write_en",
                                   "size_code", "strb", "rsp_ready")}
    bridge.update(req_data="cpu.wdata", **{p: p for p in response})
    spec = [("", "out", request), ("", "in", response), ("", "out", observe)]
    if core_inputs:
        spec.append(("", "in", core_inputs))
        cpu.update({p: p for p in core_inputs})
    lines = [f"module {name}(", "    in clk: clock, in rst: bit,", ports(spec), ") {",
             "    sync rising(clk) reset high(rst) {", instance("cpu", processor, cpu),
             instance("bridge", adapter, bridge)]
    lines.extend(f"        drive {p} = bridge.{p}" for p in request)
    lines.extend(f"        drive {p} = cpu.{p}" for p in observe)
    return "\n".join([*lines, "    }", "}", ""])


def materialize(work, name):
    if name not in PROFILES:
        raise ValueError(f"unknown machine configuration {name}")
    profile = "moved" if name == "moved" else "full"
    sources = {key: (EXAMPLES / "rv32" / f"{key}.xdl").read_text()
               for key in ("MachineCore32", "MachineCsr")}
    sources["CoreAxi"] = axi_wrapper()
    return generate.materialize(work, profile, trace=OBSERVE, cpu_sources=sources,
                                firmware_source="poll.S" if name == "poll" else "traps.S")


def project(work, name):
    materialize(work, name)
    profile = "moved" if name == "moved" else "full"
    top, graph, links = system.design(profile)
    top.outputs.update(local.EXTRA)
    del graph["Core32"]
    graph.update(local.GRAPH)
    graph["CoreAxi"] = dict(graph["CoreAxi"], cpu="MachineCore32")
    return replay.verify_project(work, profile, (top, graph, links),
                                 firmware_source="poll.S" if name == "poll" else "traps.S")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=PROFILES)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    if any(args.directory.iterdir()):
        parser.error("expected an empty directory")
    print(materialize(args.directory, args.profile))
