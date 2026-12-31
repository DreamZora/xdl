"""Emit clean-path artifacts, inspect the hierarchy and synthesize a separate branch."""
from functools import partial
from pathlib import Path
from time import perf_counter_ns

from xumi_tools.process import checked

from ...stage7d.measure import digest
from ...stage8a.system_netlist import RTL
from ...syntax.verify_rtl import ROOT, run, yosys_read
from . import TOP, TARGETS

# N4a and N4b share the same tool boundary. Keep failures past TemporaryDirectory.
tool = partial(checked, records=ROOT / "target/n4-process")


def source(target):
    return f"input.{target}" if target in RTL else "raw.v"


def build(project: Path, folder: Path, compiler: Path, args, target, *, top=TOP, scalar=False):
    if target not in TARGETS:
        raise ValueError(f"unsupported output {target}")
    folder.mkdir()
    rtl = target in RTL
    exported = folder / (source(target) if rtl else "input.il")
    start = perf_counter_ns()
    text = run(project, "/usr/bin/time", "-f", "%M", "-o", str(folder/"emit.rss"),
               "/usr/bin/env", "PATH=", compiler, *args, "--emit", target, timeout=300)
    emitted = perf_counter_ns()
    exported.write_text(text)
    del text
    read = yosys_read(target, "input") if rtl else "read_rtlil input.il"
    inspect = "proc; memory_share; memory_collect; opt_clean" if rtl else "write_verilog -noattr raw.v"
    script = (f"{read}; hierarchy -check -top {top}; design -save src; {inspect}; "
              "check -assert; write_json hierarchy.json; design -load src; "
              f"synth -flatten -noabc -top {top}; check -assert; scc -expect 0; "
              "select -assert-none t:$mem*; write_json cells.json; write_verilog -noattr netlist.v")
    synth = perf_counter_ns()
    outputs = ["yosys.rss", "hierarchy.json", "cells.json", "netlist.v"]
    if not rtl:
        outputs.append("raw.v")
    tool(folder, "/usr/bin/time", "-f", "%M", "-o", "yosys.rss",
         "yosys", "-q", "-p", script, timeout=900, inputs=[exported.name],
         outputs=outputs, time_report="yosys.rss")
    parsed = perf_counter_ns()
    # Large single-bit graphs are checked by round trip and then parsed in
    # gate_replay. The optional scalar control separately parses those too.
    to_parse = (source(target), "netlist.v") if scalar else (() if target == "gates" else (source(target),))
    for name in to_parse:
        language = "-g2012" if name.endswith(".sv") else "-g2001"
        tool(folder, "iverilog", language, "-tnull", "-s", top, name, inputs=[name], timeout=3600)
    finished = perf_counter_ns()
    result = dict(bytes=exported.stat().st_size, sha256=digest(exported),
                  original_sha256=digest(folder/source(target)), mapped_sha256=digest(folder/"netlist.v"))
    cost = dict(emit_ns=emitted-start, yosys_ns=parsed-synth, parse_ns=finished-parsed,
                emit_kib=int((folder/"emit.rss").read_text()),
                yosys_kib=int((folder/"yosys.rss").read_text()))
    return result, cost


def gate_replay(root, target, stage, trace, *, top=TOP, guard=True):
    """Replay an unchanged single-bit graph using verified parallel lane packing."""
    from .pack import compact, guarded
    from .bench import replay
    folder = root / target / (stage+"_packed")
    folder.mkdir()
    start = perf_counter_ns()
    for name in ("tb.v", "trace.hex"):
        (folder/name).hardlink_to(root/name)
    if stage == "mapped":
        source_graph = folder.parent / "cells.json"
    elif stage == "raw" and target == "gates":
        (folder/"input.il").hardlink_to(folder.parent/"input.il")
        tool(folder, "yosys", "-q", "-p",
             f"read_rtlil input.il; hierarchy -check -top {top}; flatten; check -assert; "
             "write_json flat.json", inputs=["input.il"], outputs=["flat.json"], timeout=600)
        source_graph = folder/"flat.json"
    else:
        raise ValueError("expected a single-bit design")
    verified = compact(folder, top, source_graph, banked=stage == "raw", runner=tool)
    file = "compact.v"
    if stage == "raw" and guard:
        file = "guarded.v"
        (folder/file).write_text(guarded((folder/"compact.v").read_text()))
        verified["ungrouped_enables_sha256"] = verified["sha256"]
        verified["sha256"] = digest(folder/file)
    written = perf_counter_ns()
    tool(folder, "iverilog", "-g2001", "-tnull", "-s", top, file, inputs=[file], timeout=900)
    parsed = perf_counter_ns()
    cost = replay(folder, file, trace)
    cost.update(pack_ns=written-start, parse_ns=parsed-written)
    return verified, cost
