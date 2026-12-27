"""Run independent readback and synthesis branches, then replay both in Icarus."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ...stage8a.system_netlist import RTL
from ...stage8b.system_hw.bench import replay
from ...stage8b.system_hw.report import emit
from ...syntax.verify_rtl import run, yosys_read
from . import TOP
from .report import check_record, inputs
from .structure import flattened, inventory


def synthesize(work, case, core, profile, target):
    read = yosys_read(target, "input") if target in RTL else "read_rtlil input.il"
    inspect = ("proc; memory_share; memory_collect; " if target in RTL else
               "write_verilog -noattr raw.v; ")
    script = (f"{read}; hierarchy -check -top {TOP}; design -save source; "
              f"{inspect}check -assert; write_json hierarchy.json; design -load source; "
              f"synth -top {TOP} -flatten -noabc; check -assert; scc -expect 0; "
              "select -assert-none t:$mem*; write_json cells.json; write_verilog -noattr netlist.v")
    start = perf_counter_ns()
    run(work, "/usr/bin/time", "-o", "rss", "-f", "%M", "yosys", "-q", "-p", script, timeout=300)
    cost = dict(ns=perf_counter_ns()-start, peak_kib=int((work/"rss").read_text()))
    raw = inventory(json.loads((work/"hierarchy.json").read_bytes())["modules"], case,
                    core, profile, target)
    result = flattened(json.loads((work/"cells.json").read_bytes())["modules"], case.ports)
    return dict(raw=raw, **result), cost


def verify(compiler, name, target):
    from ..system import prepare
    core, profile = name.split("/")
    with TemporaryDirectory(prefix="xdl-dma-hw-") as tmp:
        work = Path(tmp)
        case = prepare(work, core, profile, compiler=compiler)
        stimulus = inputs(work, case, core, profile)
        source, stats = emit(work, compiler, case, target)
        original = work / (f"input.{target}" if target in RTL else "input.il")
        original.write_bytes(source)
        result, yosys = synthesize(work, case, core, profile, target)
        result.update(bytes=stats["bytes"], sha256=stats["sha256"])
        check_record(case.graph, profile, target, result)
        raw_ns = replay(original if target in RTL else work/"raw.v", case)
        mapped_ns = replay(work/"netlist.v", case)
        return stimulus, result, dict(export=stats, yosys=yosys, raw_ns=raw_ns, mapped_ns=mapped_ns)
