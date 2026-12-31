"""Isolate RV32I components, the AXI bridge, and the interrupt-capable core."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..axi_lite import bridge, replay as axi
from ..interrupts import local
from ..machine import compat
from ..mcu import replay
from ..rv32.parts.__main__ import PARTS, cases
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import check_hierarchy, check_ports
from ..stage7d.measure import digest, version
from ..syntax.check import simulate
from .clocks import TARGETS, lower
from .small import check_cells


def verify(work, binary, ports, graph, sequences):
    cmd = [binary, *replay.command(work, ports.name)]
    result = dict(sources=replay.files(work), sequences={})
    for label, rows in sequences.items():
        payload = vectors_text(SimpleNamespace(vectors=rows))
        result["sequences"][label] = dict(samples=len(rows),
                                          vectors_sha256=sha256(payload.encode()).hexdigest())
    for target in TARGETS:
        report, stages = lower(work, cmd, ports.name, target)
        result[target] = report
        raw = stages["raw"]
        check_hierarchy(raw, graph, netlist=True)
        check_cells(target, (c["type"] for unit in raw.values() for c in unit["cells"].values()
                             if c["type"] not in raw))
        for phase, modules in stages.items():
            check_ports(modules[ports.name], ports.inputs, ports.outputs)
            (work / "dut.v").write_bytes((work / (phase + ".v")).read_bytes())
            for rows in sequences.values():
                simulate(work, ports, rows, "v", simulation_timeout=90)
    return result


def programs(work):
    # The R6a.1 ISA schedules do not enable interrupts. Hold the three
    # external lines low and require both extra CSRs to stay zero.
    rows, data = compat.suite(work)
    counts = (len(rows), len(data["instructions"]), data["traps"])
    if counts != (8018, 38, 26):
        raise ValueError(f"unexpected ISA coverage {counts}")
    extra = dict(mie=0, mip=0, interrupt=0)
    return [(dict(pins, msip=0, mtip=0, meip=0), after | extra, before | extra)
            for pins, after, before in rows]


def run(binary):
    results = {}
    for case in cases():
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            label = case.name + ".xum"
            (work / label).write_bytes((PARTS / label).read_bytes())
            results[case.name] = verify(work, binary, case, {case.name: {}}, dict(part=case.vectors))
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        _, _, ports = axi.prepare(work, "AxiBridge", {})
        results[ports.name] = verify(work, binary, ports, {ports.name: {}},
                                     dict(split=list(bridge.vectors())))
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        ports, graph, _ = replay.leaf(work, local, directory="rv32")
        results[ports.name] = verify(work, binary, ports, graph,
                                     dict(interrupts=local.suite()[0], rv32i=programs(work)))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    if args.json and args.json.resolve() == binary:
        parser.error("choose a separate output path")
    identity = digest(binary)
    parts = run(binary)
    samples = sum(row["samples"] for part in parts.values() for row in part["sequences"].values())
    if samples != 19892 or identity != digest(binary):
        raise ValueError(f"compiler changed or unexpected sample count {samples}")
    tools = [version(binary, "--version"), version("yosys", "-V"), version("iverilog", "-V")]
    report = dict(compiler=identity, tools=tools, samples=samples, parts=parts)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"{len(parts)} units, {samples} samples per target before and after synthesis")


if __name__ == "__main__":
    main()
