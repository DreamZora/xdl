"""Replay each independently emitted native MCU before and after synthesis."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ...stage8a.system_netlist import RTL
from ...syntax.verify_rtl import run, yosys_read
from ..system import prepare
from .bench import replay
from .report import emit, stimulus
from .structure import TOP, inventory, mapped


def synthesize(work, case, target):
    read = yosys_read(target, "input") if target in RTL else "read_rtlil input.il"
    # Preserve the original source for synthesis. Inspect the two inferred
    # memories before optimizations can remove constant bits from ROM.
    inspect = ("proc; memory_share; memory_collect; " if target in RTL else
               "write_verilog -noattr raw.v; ")
    program = (f"{read}; hierarchy -check -top {TOP}; design -save source; "
               f"{inspect}check -assert; write_json hierarchy.json; design -load source; "
               f"synth -top {TOP} -flatten -noabc; check -assert; scc -expect 0; "
               "select -assert-none t:$mem*; write_json cells.json; write_verilog -noattr netlist.v")
    start = perf_counter_ns()
    run(work, "/usr/bin/time", "-o", "rss", "-f", "%M", "yosys", "-q", "-p", program, timeout=300)
    ns = perf_counter_ns() - start
    peak = int((work / "rss").read_text())

    def load(name):
        return json.loads((work / name).read_bytes())["modules"]

    raw = inventory(load("hierarchy.json"), case, target)
    netlist = mapped(load("cells.json"), case.ports)
    return raw, netlist, dict(ns=ns, peak_kib=peak)


def verify(compiler, name, target):
    with TemporaryDirectory(prefix="xumi-mcu-") as tmp:
        work = Path(tmp)
        case = prepare(work, *name.split("/"))
        inputs = stimulus(work, case)
        code, export = emit(work, compiler, case, target)
        original = work / (f"input.{target}" if target in RTL else "input.il")
        original.write_bytes(code)
        raw, netlist, yosys = synthesize(work, case, target)
        before = replay(original if target in RTL else work/"raw.v", case)
        after = replay(work/"netlist.v", case)
        result = dict(bytes=export["bytes"], sha256=export["sha256"], raw=raw, mapped=netlist)
        return inputs, result, dict(export=export, yosys=yosys, raw_ns=before, mapped_ns=after)
