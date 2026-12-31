"""Run both complete stations, including independent receiving CPUs."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...mcu.audit import _equal
from ...rv32.__main__ import run
from .edits import project_edits
from .evidence import MESSAGE, capture, inspect, interrupt_write
from .project import ARGS, GROUPS, ROOTS, build, materialize
from .receiver import receive


def scale(compiler, work, mode):
    graph = json.loads(run(work, compiler, *ROOTS, "--emit", "source-graph"))
    units = json.loads(run(work, compiler, *ARGS, "--emit", "ir"))["definitions"]
    paths = json.loads(run(work, compiler, *ARGS, "--emit", "map"))["paths"]
    files = sorted(work.rglob("*.xum"))
    _equal("library roots", {b["path"] for b in graph["bindings"]},
           {f"packages/{lib}/soc/{lib}.xum" for lib in GROUPS})
    _equal("source inventory", len(graph["files"]), len(files))
    _equal("computed stations", set(paths.values()), set(units))
    _equal("cache", "station.machine.cache" in paths, mode == "handoff")
    _equal("reachable child count", len(paths)-1, 22 if mode == "handoff" else 17)
    instances = [units[name] for name in paths.values()]
    signals = [signal for unit in instances for signal in unit["signals"].values()]
    memory = {"ram": 0, "rom": 0}
    for unit in instances:
        for store in unit.get("memories", {}).values():
            memory[store["kind"]] += store["width"] * store["depth"]
    return dict(xumi_files=len(files), xumi_lines=sum(len(p.read_text().splitlines()) for p in files),
                library_keys=sorted(b["key"] for b in graph["bindings"]),
                children=len(paths)-1, specializations_including_root=len(units),
                max_depth=max(key.count(".") for key in paths),
                ir_register_bits=sum(s["width"] for s in signals if s["role"] == "register"),
                ir_memory_bits=memory, ir_nodes=sum(len(unit["nodes"]) for unit in instances),
                ir_signals=len(signals), clocks=["sys_clk", "io_clk"])


def replay(work, compiler, uart, pico):
    rom = build(work)
    result = {}
    for mode in ("off", "handoff"):
        probes, delivery = work/mode/"audit", work/mode/"delivery"
        materialize(probes, mode, rom, debug=True)
        materialize(delivery, mode, rom, debug=False)
        trace = capture(compiler, probes)
        record = inspect(trace, mode, rom)
        record["restart"] = interrupt_write(compiler, probes)
        record["scale"] = scale(compiler, delivery, mode)
        design = delivery/"station.v"
        run(delivery, compiler, *ARGS, "--emit", "v", "-o", design)
        outside = receive(work, design, MESSAGE, uart, pico)
        _equal("RTL vs interpreted pin transitions",
               {k: outside[k] for k in record["pins"]}, record["pins"])
        record["receiver"] = outside
        record["edits"] = project_edits(compiler, probes, mode, rom, trace)
        result[mode] = record
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--uart", type=Path, required=True)
    parser.add_argument("--pico", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        result = replay(Path(tmp), args.compiler.resolve(), args.uart.resolve(), args.pico.resolve())
        print(json.dumps(result, sort_keys=True, indent=2))
