"""Run the existing NativeMcu readback and Icarus flow on a two-stage core."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...r5.hardware.paths import longest, return_flops
from ...round2.enable.check import logic
from ...stage7d.measure import digest
from ...stage8a.system_netlist import RTL
from ...stage8b.system_hw.bench import replay
from ...stage8b.system_hw.report import emit
from ...stage8b.system_hw.runner import synthesize
from ...stage8b.system_hw.structure import TOP
from .report import baseline, check_record, delta


def stage_bits(top):
    """Count named state by its physical Q bits after flattening."""
    outputs = {b for cell in top["cells"].values() if "DFF" in cell["type"]
               for b in cell["connections"]["Q"]}
    result = {}
    for name in ("phase", "offered_pc", "arbitrate", "killed"):
        net = top["netnames"].get(f"board.soc.core.cpu.{name}")
        result[name] = len(outputs.intersection(net["bits"])) if net else 0
    return result


def verify(compiler, name, target):
    from ..system import prepare
    bus, profile = name.split("/")
    with TemporaryDirectory(prefix="xumi-pipe-") as tmp:
        work = Path(tmp)
        case = prepare(work, bus, profile)
        stimulus = digest(work / "vectors.jsonl")
        source, stats = emit(work, compiler, case, target)
        original = work / (f"input.{target}" if target in RTL else "input.il")
        original.write_bytes(source)
        raw, mapped, yosys = synthesize(work, case, target)
        top = json.loads((work / "cells.json").read_bytes())["modules"][TOP]
        gates = logic(top["cells"].values())
        gates.update(path=longest(top), cpu=stage_bits(top))
        if bus != "axi":
            gates["response"] = return_flops(top)
        del top
        result = dict(raw=raw, mapped=mapped, logic=gates, bytes=stats["bytes"], sha256=stats["sha256"])
        result["delta"] = delta(baseline()["projects"][name][target], result)
        check_record(bus, case, target, result)
        raw_ns = replay(original if target in RTL else work/"raw.v", case)
        mapped_ns = replay(work/"netlist.v", case)
        return stimulus, result, dict(export=stats, yosys=yosys, raw_ns=raw_ns, mapped_ns=mapped_ns)
