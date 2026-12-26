"""Replay the exact R6a.2 interrupt fabric through both Rust RTLIL backends."""
import argparse
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..irq_scale import generate, model
from ..mcu.replay import command, files
from ..stage7a.runner import check_hierarchy, check_ports, invoke, success
from ..stage7d.measure import digest, version
from ..syntax.check import simulate
from ..syntax.verify_rtl import ROOT, run, write_dut
from .small import check_cells
from .system_cases import require, vectors_hash

BASELINE = ROOT / "docs/measurements/irq-scale.json"
TARGETS = ("rtlil", "gates")


def check_endpoints(modules, banks):
    """Use module-local bit IDs to check both input levels and the pending readback."""
    top = modules["IrqTree"]
    bank = modules["IrqBank"]
    for i in range(banks):
        if top["cells"][f"group{i}"]["connections"]["events"] != top["ports"][f"events{i}"]["bits"]:
            raise ValueError(f"group{i}: wrong events bus")
    for i in range(32):
        pins = bank["cells"][f"line{i}"]["connections"]
        for pin, field in (("pulse", "events"), ("pending", "pending")):
            if pins[pin] != [bank["ports"][field]["bits"][i]]:
                raise ValueError(f"line{i}: wrong {field} bit")


def state_bits(module, target, expected, *, raw):
    kinds = Counter()
    state = []
    for cell in module["cells"].values():
        kind = cell["type"]
        if raw and kind in ("IrqBank", "IrqCell"):
            continue
        kinds[kind] += 1
        pins = cell["connections"]
        if (target == "gates" or not raw) and any(len(v) != 1 for v in pins.values()):
            raise ValueError(f"{target}: multi-bit gate pin")
        if "dff" in kind.lower():
            state.extend(pins["Q"])
        elif not raw and kind not in ("$scopeinfo", "$_AND_", "$_OR_", "$_XOR_", "$_NOT_", "$_MUX_"):
            raise ValueError(f"{target}: unexpected synthesized cell {kind}")
    if raw:
        check_cells(target, kinds)
    if len(state) != expected or len(set(state)) != expected or any(type(i) != int for i in state):
        raise ValueError(f"{target}: expected {expected} independent register bits")
    return kinds


def inventory(modules, banks, target):
    top, graph, _ = model.design(banks)
    check_hierarchy(modules, graph, netlist=True)
    check_ports(modules[top.name], top.inputs, top.outputs)
    check_endpoints(modules, banks)
    kinds = Counter()
    for unit, copies, width in (("IrqTree", 1, 0), ("IrqBank", banks, 32), ("IrqCell", 32*banks, 1)):
        for kind, n in state_bits(modules[unit], target, width, raw=True).items():
            kinds[kind] += n * copies
    return dict(raw_types=dict(kinds), raw_cells=sum(kinds.values()), raw_state_bits=banks*64)


def replay(work, compiler, target, banks, rows):
    text = success(invoke(work, [compiler, *command(work, "IrqTree")], "--emit", target))
    path = work / target
    path.mkdir()
    artifact = path / "input.il"
    artifact.write_text(text)
    run(path, "yosys", "-q", "-p",
        "read_rtlil input.il; hierarchy -check -top IrqTree; check -assert; "
        "write_json raw.json; write_verilog -noattr raw.v; "
        "synth -flatten -noabc -top IrqTree; check -assert; scc -expect 0; "
        "write_json synth.json; write_verilog -noattr synth.v", timeout=120)
    result = inventory(json.loads((path / "raw.json").read_bytes())["modules"], banks, target)
    top = model.design(banks)[0]
    module = json.loads((path / "synth.json").read_bytes())["modules"][top.name]
    check_ports(module, top.inputs, top.outputs)
    kinds = state_bits(module, target, banks*64, raw=False)
    result.update(bytes=artifact.stat().st_size, sha256=digest(artifact),
                  cells=sum(kinds.values()), scopeinfo=kinds["$scopeinfo"], flip_flops=64*banks, checked={})
    for step in ("raw", "synth"):
        write_dut(path, (path / (step + ".v")).read_text(), "v")
        simulate(path, top, rows, "v", simulation_timeout=120)
        result["checked"][step] = len(rows)
    return result


def project(work, compiler, banks):
    generate.materialize(work, banks)
    rows, events = model.suite(banks, quick=False)
    prior = json.loads(BASELINE.read_bytes())["projects"][str(banks)]
    result = dict(children=33*banks, events=events, manifest_sha256=digest(work / "project.json"),
                  samples=len(rows), sources=files(work), vectors_sha256=vectors_hash(rows))
    require(result, prior, f"{banks} banks")
    result["outputs"] = {}
    for target in TARGETS:
        result["outputs"][target] = replay(work, compiler, target, banks, rows)
        print(f"{banks} banks, {target}: {len(rows)} samples raw and synthesized", flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--banks", type=int, choices=(30, 31, 32))
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    if args.json and args.json.resolve() in (compiler, BASELINE):
        parser.error("choose a separate output path")
    tools = [version(compiler, "--version"), version("yosys", "-V"), version("iverilog", "-V")]
    report = dict(compiler=digest(compiler), tools=tools, baseline=digest(BASELINE), projects={})
    for banks in ([args.banks] if args.banks else (30, 31, 32)):
        with TemporaryDirectory() as temp:
            report["projects"][str(banks)] = project(Path(temp), compiler, banks)
    if digest(compiler) != report["compiler"] or digest(BASELINE) != report["baseline"]:
        raise ValueError("compiler or R6a.2 baseline changed during replay")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
