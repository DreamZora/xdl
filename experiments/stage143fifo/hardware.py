"""Keep the external bus intact and split internal vector nets for Icarus."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.rtl_map.audit import require
from experiments.stage7a.runner import check_ports
from experiments.stage8c import bench
from experiments.stage8c.hardware import FILES
from experiments.stage13.hardware import logic
from experiments.syntax.verify_rtl import check_language, run, yosys_read


def hardware(design, events, artifacts, fault=None):
    costs = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        bench.prepare(work, design, events)
        for fmt, name in FILES.items():
            (work / name).write_text(artifacts[fmt])
            if fmt in ("v", "sv"):
                check_language(work, fmt)
                load, source = f"{yosys_read(fmt)}; proc", name
                raw = "opt_clean; memory_collect; check -assert; write_json raw.json"
            else:
                load, source = f"read_rtlil {name}", "raw.v"
                raw = "splitnets; check -assert; write_json raw.json; write_verilog -noattr raw.v"
            # Export a separate raw path; costs are recorded before splitting
            # wires. Long repeated-bit aliases are slow in vvp.
            script = (
                f"{load}; hierarchy -check -top {design.top}; design -save original; "
                f"{raw}; design -load original; "
                f"synth -top {design.top} -flatten -noabc; check -assert; "
                "scc -expect 0; select -assert-none t:$mem*; write_json mapped.json; "
                "splitnets; check -assert; write_json split.json; write_verilog -noattr split.v"
            )
            run(work, "yosys", "-q", "-p", script, timeout=90)
            for stage in ("raw", "mapped", "split"):
                module = json.loads((work / f"{stage}.json").read_text())["modules"][design.top]
                check_ports(module, design.inputs, design.outputs)
                if stage == "mapped":
                    costs[fmt] = logic(module)
                if stage == "split":
                    require(costs[fmt] == logic(module), (fmt, "split changed costs"))
            if source == "raw.v":
                check_language(work, "v", "raw")
            check_language(work, "v", "split")
            bench.replay(work, design, events, source, fault)
            bench.replay(work, design, events, "split.v", fault)
    return costs
