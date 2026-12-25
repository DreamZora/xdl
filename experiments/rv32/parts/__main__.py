"""R1 component checks on Rust, two RTL dialects and two generic netlists."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...stage5.runner import edit
from ...stage6a.oracle import vectors_text, verify_trace
from ...stage7a.runner import check_ports, invoke, success
from ...syntax.check import simulate
from ...syntax.verify_rtl import ROOT, ToolFailure, run, write_dut, yosys_read
from . import oracle, registers

PARTS = ROOT / "examples/rv32"
# First differing sample and actual value. The original vector supplies the expected value.
FIRST = {"Imm32": (36, 0xfffff802), "Decode32": (783, 0), "Alu32": (174, 0),
         "Lane32": (241, 4), "RegFile": (34, 2)}


def cases():
    ports = (
        ("Imm32", dict(insn=32), dict(imm=32), oracle.imm_vectors),
        ("Decode32", dict(insn=32), dict(kind=6, rd=5, rs1=5, rs2=5), oracle.decode_vectors),
        ("Alu32", dict(a=32, b=32, op=4), dict(y=32), oracle.alu_vectors),
        ("Lane32", dict(offset=2, size=2, unsigned_load=1, word=32, store_data=32),
         dict(aligned=1, load=32, byte_en=4, wdata=32), oracle.lane_vectors),
    )
    for name, inputs, outputs, vectors in ports:
        yield SimpleNamespace(name=name, inputs=inputs, outputs=outputs, latch=None,
                              domains={}, vectors=list(vectors()))
    bank = dict(clk=1, rst=1, we=1, rd=5, wd=32, rs1=5, rs2=5)
    domain = SimpleNamespace(reset="rst", clock="clk", edge="rising", active_high=True,
                             async_sync=False)
    vectors = [(i, new, old or dict(q1=0, q2=0)) for i, old, new in registers.register_vectors()]
    yield SimpleNamespace(name="RegFile", inputs=bank, outputs=dict(q1=32, q2=32),
                          domains={"sync": domain}, latch=None, vectors=vectors)


def hardware(work, case, target, rtl):
    if f"xdl:{case.name}.xdl:" not in rtl:
        raise ValueError("missing RTL source information")
    write_dut(work, rtl, target)
    simulate(work, case, case.vectors, target)
    log = run(work, "yosys", "-p",
              f"{yosys_read(target)}; synth -top {case.name} -noabc; check -assert; "
              "ltp -noff; write_json netlist.json; write_verilog -noattr netlist.v")
    module = json.loads((work / "netlist.json").read_text())["modules"][case.name]
    check_ports(module, case.inputs, case.outputs)
    cells = module["cells"].values()
    dffs = sum("DFF" in c["type"] for c in cells)
    if dffs != (31 * 32 if case.domains else 0) or any("LATCH" in c["type"] for c in cells):
        raise ValueError(f"{case.name}: unexpected sequential logic")
    depth, = re.findall(rf"Longest topological path in {case.name} \(length=(\d+)\)", log)
    write_dut(work, (work / "netlist.v").read_text(), "v")
    simulate(work, case, case.vectors, "v")
    return dict(cells=len(cells), dffs=dffs, depth=int(depth), rtl_bytes=len(rtl.encode()))


def fault(work, cmd, case, path):
    old, new, pin = oracle.FAULTS[case.name]
    path.write_text(edit(path.read_text(), old, new))
    n, value = FIRST[case.name]
    phase = "before" if case.domains else "after"
    want = case.vectors[n-1][2 if case.domains else 1][pin]
    message = f"sample {n} phase={phase} signal={pin} expected={want} actual={value}"
    failed = invoke(work, cmd, "--sim", "vectors.jsonl")
    prefix = rf"{case.name}\.xdl:\d+:\d+: E_MISMATCH: "
    if (failed.returncode != 1 or len(failed.stdout.splitlines()) != n-1
            or not re.match(prefix + re.escape(message) + " ", failed.stderr)):
        raise ValueError(f"{case.name}: expected {message}, got {failed.stderr[:240]}")
    width = case.outputs[pin]
    label = "before" if case.domains else "expected"
    needle = f"sample {n}: {pin}={value:0{width}b} {label}_{pin}={want:0{width}b} "
    for target in ("sv", "v"):
        write_dut(work, success(invoke(work, cmd, "--emit", target)), target)
        try:
            simulate(work, case, case.vectors, target)
        except ToolFailure as exc:
            if exc.tool != "vvp" or needle not in str(exc):
                raise
        else:
            raise ValueError(f"{case.name}: {target} missed {message}")
    return failed.stderr.split(" inputs=")[0]


def probe(work, compiler):
    errors = {}
    for name, expr, code in (("overrun", "slice(x, 32, 1)", "E_RANGE"),
                             ("bad_width", "slice(x, 30, 0)", "E_TYPE"),
                             ("variable_bit", "bit_at(x, i)", "E_CONST"),
                             ("shift", "x >> i", "E_SYNTAX")):
        y = "bit" if name == "variable_bit" else "uint[32]"
        text = f"module Probe(in x: uint[32], in i: uint[5], out y: {y}) {{ drive y = {expr} }}"
        (work / "Probe.xdl").write_text(text)
        result = invoke(work, [compiler, "Probe.xdl"])
        if (result.returncode != 1 or result.stdout or
                not re.match(rf"Probe\.xdl:1:\d+: {code}: ", result.stderr)):
            raise ValueError(f"unexpected {name} diagnostic: {result.stderr}")
        errors[name] = result.stderr.strip()
    # A malformed host-side address must be rejected, not silently wrapped to x0.
    (work / "RegFile.xdl").write_text(registers.source())
    bad = dict(rst=1, we=0, rd=32, wd=0, rs1=0, rs2=0)
    (work / "invalid.jsonl").write_text(json.dumps(dict(inputs=bad)) + "\n")
    result = invoke(work, [compiler, "RegFile.xdl"], "--sim", "invalid.jsonl")
    if (result.returncode != 1 or result.stdout or
            "E_VECTOR: sample 1: input rd=32 does not fit 5 bits" not in result.stderr):
        raise ValueError(f"bad register index accepted or misdiagnosed: {result.stderr}")
    errors["write_index"] = result.stderr.strip()
    return errors


def check(work, compiler, case, *, linear=False):
    path = work / f"{case.name}.xdl"
    text = (PARTS / path.name).read_text()
    if case.name == "RegFile":
        if registers.source() != text:
            raise ValueError("RegFile differs from its generator")
        text = registers.source(linear=linear)
    path.write_text(text)
    cmd = [compiler, path.name]
    vectors = vectors_text(case)
    (work / "vectors.jsonl").write_text(vectors)
    verify_trace(case, success(invoke(work, cmd, "--sim", "vectors.jsonl")))
    ir = json.loads(success(invoke(work, cmd, "--emit", "ir")))
    result = dict(samples=len(case.vectors), vectors_sha256=sha256(vectors.encode()).hexdigest(),
                  source_sha256=sha256(text.encode()).hexdigest(), xdl_lines=len(text.splitlines()),
                  nodes=len(ir["nodes"]))
    for fmt in ("sv", "v"):
        result[fmt] = hardware(work, case, fmt, success(invoke(work, cmd, "--emit", fmt)))
    if not linear:
        result["first_error"] = fault(work, cmd, case, path)
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", required=True, type=Path)
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    digest = sha256(compiler.read_bytes()).hexdigest()
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        report = dict(compiler_sha256=digest, yosys=run(work, "yosys", "-V").strip(),
                      iverilog=run(work, "iverilog", "-V").splitlines()[0],
                      diagnostics=probe(work, compiler), parts={})
        for case in cases():
            result = check(work, compiler, case)
            report["parts"][case.name] = result
            print(case.name, result["samples"], "matched on five paths,", result["first_error"])
            if case.name == "RegFile":
                report["linear_read_control"] = check(work, compiler, case, linear=True)
                print("RegFile linear read control", result["samples"], "matched on five paths")
    if sha256(compiler.read_bytes()).hexdigest() != digest:
        raise ValueError("compiler changed during run")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
