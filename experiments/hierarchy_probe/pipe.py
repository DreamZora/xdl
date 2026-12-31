"""Require both Xumi wiring orders, the two independent oracles and loop rejection."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..project_manifest.fixtures import HERE as MANIFEST, pipe_design, pipeline
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text, verify_trace
from ..stage7a.runner import check_hierarchy, invoke, success
from ..syntax.check import simulate
from ..syntax.verify_rtl import ROOT, ToolFailure, run, write_dut, yosys_read
from .loops import edit_ring, pure_loop

HERE = Path(__file__).resolve().parent
HANDSHAKES = "accepted=32 delivered=32 stalled=12 simultaneous=28"
EXPECTED = {"Pipe": {"a": "Fifo2$W$8", "b": "Fifo2$W$8"}, "Fifo2$W$8": {}}


def handshakes(work, top, target, *, broken=False):
    """Count transfers online, independently of the precomputed vectors."""
    run(work, "iverilog", "-g2012", "-s", "tb", f"-DDUT={top}", "-o", "sim",
        f"dut.{target}", HERE / "tb.sv")
    if broken:
        try:
            run(work, "vvp", "sim", "+ignore_full")
        except ToolFailure as error:
            if error.code == 1 and "FATAL:" in str(error) and " expected=2 saw=9\n" in str(error):
                return "expected=2 saw=9"
            raise
        raise ValueError("lost backpressure went undetected")
    result = run(work, "vvp", "sim").strip()
    if result != HANDSHAKES:
        raise ValueError(f"unexpected handshakes: {result}")
    return result


def rtl(work, top, text, target, rows):
    write_dut(work, text, target)
    design = pipe_design(top)
    simulate(work, design, rows, target)
    counts = handshakes(work, top, target)
    run(work, "yosys", "-q", "-p",
        f"{yosys_read(target)}; hierarchy -check -top {top}; proc; write_json hierarchy.json; "
        "flatten; check -assert; scc -expect 0; write_json flat.json; "
        f"synth -top {top} -noabc; check -assert; write_verilog -noattr netlist.v")
    if top == "Pipe":
        modules = json.loads((work / "hierarchy.json").read_text())["modules"]
        check_hierarchy(modules, EXPECTED, netlist=True)
    cells = json.loads((work / "flat.json").read_text())["modules"][top]["cells"]
    # Two FIFOs, each with two data bytes and two occupancy bits.
    state_bits = sum(len(c["connections"]["Q"]) for c in cells.values() if c["type"] == "$dff")
    if state_bits != 36:
        raise ValueError(f"{top} expected 36 state bits, got {state_bits}")
    write_dut(work, (work / "netlist.v").read_text(), "v")
    simulate(work, design, rows, "v")
    return dict(handshakes=counts, samples=len(rows), netlist_samples=len(rows),
                state_bits=state_bits, combinational_loops=0)


def order(work, binary, name, text, case):
    (work / name).write_text(text)
    cmd = [binary, name, "--lib", "Fifo2.xum"]
    graph = json.loads(success(invoke(work, cmd, "--emit", "ir")))
    check_hierarchy(graph["definitions"], EXPECTED)
    trace = success(invoke(work, cmd, "--sim", "vectors.jsonl"))
    verify_trace(case, trace)
    results = dict(interpreter_samples=len(case.vectors))
    for dialect in ("sv", "v"):
        emitted = success(invoke(work, cmd, "--emit", dialect))
        results[dialect] = rtl(work, "Pipe", emitted, dialect, case.vectors)
    return results


def probe(work, binary):
    identity = sha256(binary.read_bytes()).hexdigest()
    case = SimpleNamespace(vectors=pipeline())
    vectors = (MANIFEST / "pipe/backpressure.jsonl").read_bytes()
    if vectors_text(case).encode() != vectors:
        raise ValueError("frozen pipeline vectors drifted")
    (work / "vectors.jsonl").write_bytes(vectors)
    (work / "Fifo2.xum").write_bytes((ROOT / "examples/fifo2/next.xum").read_bytes())
    fifo = success(invoke(work, [binary, "Fifo2.xum"], "--emit", "v"))
    chain = fifo + "\n" + (HERE / "Chain.v").read_text()
    report = dict(compiler_sha256=identity, vectors_sha256=sha256(vectors).hexdigest(),
                  iverilog=run(work, "iverilog", "-V").splitlines()[0],
                  yosys=run(work, "yosys", "-V").strip(),
                  reference=rtl(work, "Chain", chain, "v", case.vectors))

    source = (HERE / "Pipe.xum").read_text()
    a, b = [s for s in source.splitlines(keepends=True) if s.lstrip().startswith("inst ")]
    for name, text in (("Pipe.xum", source), ("Reversed.xum", edit(source, a + b, b + a))):
        report[name] = order(work, binary, name, text, case)

    (work / "NoBack.xum").write_text(edit(source, "b.ready_in", "1"))
    command = [binary, "NoBack.xum", "--lib", "Fifo2.xum"]
    write_dut(work, success(invoke(work, command, "--emit", "v")), "v")
    report["lost_backpressure"] = handshakes(work, "Pipe", "v", broken=True)
    report["pure_loop"] = pure_loop(work, binary)
    report["body_edit"] = edit_ring(work, binary)
    if sha256(binary.read_bytes()).hexdigest() != identity:
        raise ValueError("compiler changed during replay")
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", required=True, type=Path)
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    try:
        with TemporaryDirectory() as directory:
            result = probe(Path(directory), args.compiler.resolve())
        report = json.dumps(result, indent=2) + "\n"
        if args.json:
            args.json.write_text(report)
        print(report, end="")
    except (ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        cli.exit(1, f"pipe acceptance failed: {exc}\n")
