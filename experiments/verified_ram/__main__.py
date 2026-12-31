"""Rebuild HX1K hard RAM, from the selected Xumi executable through bitstream replay."""
import argparse
import json
from pathlib import Path
import subprocess

from xumi_tools.coverage import require
from ..stage11.flow import MANIFEST, resolve, tools
from ..stage33b.__main__ import digest, run
from ..stage36a.audit import elaborated
from ..stage39b import flow, paths
from ..stage52ram import faults, layout, replay, vectors
from ..stage52ram.__main__ import summary
from ..stage53io.__main__ import execute, NATIVE
from ..stage64ram.__main__ import encode, interpret
from ..stage66replay import INPUTS, OUTPUTS, bench, stimulus
from ..stage68hard import reference
from ..stage68hard.__main__ import check
from ..stage68hard.device import simulate
from . import HERE, audit, load, old, raw_read


def masked(out, compiler, base, model):
    work, extra = out / "masked", out / "lanes"
    result = flow.build(work, 512, "manual_sv", {"default": compiler}, base, model)
    result["paths"] = paths.report(work)
    flow.internal(work, 512, model, result)
    wiring = layout.audit(work, 512)
    trace = replay.execute(work, extra, 512, "manual_sv", compiler, model, result)
    errors = faults.observe(work, extra, 512, wiring, model)
    # Re-run the complete, unmodified bitstream after the three faults.
    restored = flow.simulate(extra, "chip", model, {"SB_RAM40_4K": 2})
    expected = vectors(512)[1]
    restored = replay.compare(restored, expected, "original image")
    (extra / "expected.log").write_text(expected)
    pins = execute(NATIVE, model, work, extra, extra, 0)
    active = dict(result["physical"], SB_RAM40_4K=2)
    require(elaborated(extra / NATIVE / "run.vvp") == active, "missing routed primitives")
    cold = dict(status=pins["status"], trace=pins["trace"], first_error=pins["first_error"],
                init_threads=pins["run"]["init_threads"])
    return dict(extra=trace, layout=wiring, faults=errors, hx=summary(result), cold=cold,
                restored=restored)


def dual_view(work, rows, writes, routed):
    """Exercise actual pre-pack RAM arrays and the original package-pin model."""
    key = "routed" if routed else "mapped"
    filename = "routed.v" if routed else "map/mapped.v"
    net = "seed41/routed.json" if routed else "map/mapped.json"
    design = load(work / net)["modules"]["top" if routed else "BufferedMeter"]
    cells = [c for c in design["cells"].values() if c["type"] != "$scopeinfo"]
    active = {}
    for cell in cells:
        kind = cell["type"]
        active[kind] = active.get(kind, 0) + 1
        if kind in ("SB_RAM40_4K", "ICESTORM_RAM"):
            require(all(cell["parameters"][f"INIT_{i:X}"] == "x" * 256 for i in range(16)),
                    "unexpected initialized memory")
    if routed:
        active["SB_RAM40_4K"] = active["ICESTORM_RAM"]
    guard = "read_verilog -defer {} -DNO_ICE40_DEFAULT_ASSIGNMENTS cells_sim.v " + filename
    guard += "; hierarchy -simcheck -top BufferedMeter"
    run(work, "yosys", "-qp", guard.format(""), log=key+".guard")
    run(work, "yosys", "-qp", guard.format("-DBLACKBOX"), status=1, log=key+".blackbox")
    error = (work / (key+".blackbox")).read_text().splitlines()[-1]
    disabled = "SB_IO" if routed else "SB_RAM40_4K"
    require(error.startswith("ERROR:") and "\\"+disabled+"'" in error
            and error.endswith("is a blackbox/whitebox module."), "incorrect blackbox rejection")
    source = bench(r"\history.0.0_RAM .RAM" if routed else r"\history.0.0 ")
    [socket] = [s for s in source.splitlines() if "Chip dut(" in s]
    links = ", ".join(f".{name}({name})" for name in (INPUTS | OUTPUTS))
    testbench = key+"_bench.v"
    (work / testbench).write_text(source.replace(socket, f"    BufferedMeter dut({links});"))
    run(work, "iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb", "-o",
        key+".vvp", filename, "cells_sim.v", testbench, log=key+".warnings")
    warnings = (work / (key+".warnings")).read_text().splitlines()
    expected = [f"output port {name} is coerced to inout." for name in ("sent", "received", "queued",
                                                                      "observed", "cursor")]
    require([row.split("warning: ")[-1] for row in warnings] == (expected if routed else []),
            "different physical port warnings")
    require(elaborated(work / (key+".vvp")) == dict(active, BufferedMeter=1), "wrong active cells")
    trace = run(work, "vvp", key+".vvp")
    (work / (key+".txt")).write_text(trace)
    record = raw_read(rows, writes, trace, (work / "trace.txt").read_text())
    return dict(active=active, disabled=disabled, raw=record, bench=digest(work/testbench),
                netlist=digest(work/filename))


def dual(work, compiler):
    # This entry rebuilds the explicit extension, clock constraints and seed 41,
    # checks the unpacked configuration and observes writes at the physical edge.
    physical = check(work, compiler)
    rows, _ = stimulus()
    (work / "logical.jsonl").write_text(encode(rows))
    logical = interpret(work, rows, compiler)
    run(work, "yosys", "-qp", "read_json seed41/routed.json; rename top BufferedMeter; "
        "write_verilog -noattr routed.v")
    _, commands = reference(rows)
    mapped, routed = [dual_view(work, rows, commands["normal"], state) for state in (False, True)]
    original = (work / "normal.txt").read_text()
    restored = simulate(work, "normal")
    require(restored == original, "write recovery")
    return dict(physical=physical, interpreter=logical, mapped=mapped, routed=routed,
                restored=digest(work / "normal.txt"))


def rebuild(out, compiler):
    out.mkdir(parents=True)
    sha = digest(compiler)
    version = subprocess.check_output([compiler, "--version"], text=True, timeout=20).strip()
    base, model, versions = tools(out, resolve(MANIFEST))
    versions["sha256"]["cells_sim"] = digest(model)
    require(versions == old("stage39b")["tools"], "different cells or tools")
    a = dual(out / "dual", compiler)
    print("dual", a["interpreter"]["events"], "events", a["routed"]["raw"], flush=True)
    b = masked(out, compiler, base, model)
    require(digest(compiler) == sha and digest(model) == a["physical"]["files"]["model"],
            "program or model changed")
    data = dict(device="hx1k-tq144", dialect=NATIVE, tools=versions, compiler=sha, version=version,
                masked=b, dual=a)
    print("masked", b["extra"]["cycles"], "cycles", b["cold"]["trace"])
    return data


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    result = rebuild(args.out.resolve(), args.compiler.resolve(strict=True))
    audit(result, digest(args.compiler), exact=args.compare)
    (args.out / "results.json").write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")
