"""Regenerate the archived N4b SV input and retain one compiled VVP program."""
import argparse
import json
from pathlib import Path
import shutil

from ..n4a.hardware.bench import freeze
from ..n4a.hardware.build import build, tool
from ..n4a.hardware.pack import compact
from ..n4a.hardware.report import provenance, versions
from ..n4b.hardware.__main__ import setup
from ..stage7d.measure import digest

HERE = Path(__file__).resolve().parent
ARCHIVES = (HERE.parent / "stage18/n4b.json", HERE.parent / "n4b/hardware/results.json")
PROFILE = "irq_retry"


def require(actual, expected, kind):
    if actual != expected:
        raise ValueError(f"archive mismatch for {kind}")


def prepare(compiler, root):
    archives = [json.loads(path.read_bytes()) for path in ARCHIVES]
    tools = versions(compiler)
    require(tools, archives[0]["tools"], "stage 18 tools")
    case = archives[0]["profiles"][PROFILE]
    sv = case["results"]["sv"]
    old = archives[1]["profiles"][PROFILE]
    require(case["trace"], old["trace"], "historical inputs")
    require(sv, old["results"]["sv"], "historical hardware")
    root.mkdir(parents=True)
    stage = root / "stage"
    generate, inspect = setup(PROFILE)
    ports, args, expected = generate(stage, compiler)
    graph, source = provenance(stage, compiler, args, expected)
    require(source, case["source"], "project, images and sources")
    trace = freeze(root, ports, top=ports.name)
    trace["vectors_sha256"] = digest(stage / "vectors.jsonl")
    require(trace, case["trace"], "testbench, vectors and trace")
    del ports.vectors
    print("project and trace matched", flush=True)
    folder = root / "sv"
    exported, _ = build(stage, folder, compiler, args, "sv", top=ports.name)
    require(exported, sv["export"], "SV and mapped netlist")
    for key, value in inspect(folder, ports, graph, "sv").items():
        require(value, sv[key], key)
    print("SV and synthesis matched", flush=True)
    packed = compact(root, ports.name, folder / "cells.json", runner=tool)
    require(packed, sv["roundtrip"]["mapped"], "roundtrip and packed netlist")
    tool(root, "iverilog", "-g2001", "-tnull", "-s", ports.name, "compact.v",
         inputs=["compact.v"], timeout=900)
    tool(root, "iverilog", "-g2001", "-s", "tb", "-o", "sim", "compact.v", "tb.v",
         inputs=["compact.v", "tb.v"], outputs=["sim"], timeout=1200)
    require(versions(compiler), tools, "tools after build")
    files = {name: digest(root / name) for name in
             ("sv/input.sv", "sv/netlist.v", "compact.v", "tb.v", "trace.hex", "sim")}
    binaries = {k: digest(Path(shutil.which(k))) for k in ("yosys", "iverilog", "vvp")}
    record = dict(tools=tools, binaries=binaries, files=files,
                  vectors_sha256=trace["vectors_sha256"], samples=trace["samples"],
                  observed_bits=trace["observed_bits"], phases=trace["phases"])
    (root / "frozen.json").write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
    print("frozen", root, files["sim"], flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", required=True, type=Path)
    cli.add_argument("--out", type=Path, required=True)
    options = cli.parse_args()
    prepare(options.compiler.resolve(strict=True), options.out.resolve())
