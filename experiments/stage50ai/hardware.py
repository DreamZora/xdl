"""Compile unmodified participant files and replay both sides of generic synthesis."""
from collections import Counter
import json

from ..stage33b.__main__ import digest, run
from ..stage39c import require
from ..stage39c.hardware import READ, bench, pack
from ..stage45ai.hardware import replay
from .grade import command
from .oracle import design, vectors


def hardware(work, task, width, compiler, fmt):
    d = design(task[0], width)
    rows, _ = vectors(task[0], width)
    path = work/f"{width[0]}x{width[1]}-{fmt}"
    path.mkdir()
    run(work, *command(task, compiler, width), "--emit", fmt, "--no-source-comments", "-o", path/"source")
    (path/"tb.sv").write_text(bench(d))
    (path/"pins.txt").write_text("".join(pack(d.inputs, r["inputs"])+"\n" for r in rows))
    raw = "source"
    if fmt in ("rtlil", "gates"):
        run(path, "yosys", "-qp", "read_rtlil source; write_verilog -noattr raw.v")
        raw = "raw.v"
    run(path, "iverilog", "-g2012" if fmt == "sv" else "-g2001", "-tnull", raw)
    trace = replay(path, d, raw, rows)
    # Record intact multiplication cells before Yosys generic lowering.
    run(path, "yosys", "-qp", READ.get(fmt, "read_rtlil source") +
        f"; hierarchy -check -top {d.top}; proc; flatten; write_json raw.json")
    graph = json.loads((path/"raw.json").read_bytes())["modules"][d.top]["cells"]
    products = sum(1 for x in graph.values() if x["type"] == "$mul")
    script = (READ.get(fmt, "read_rtlil source")+f"; synth -top {d.top} -flatten -noabc; "
              "check -assert; write_verilog -noattr mapped.v; write_json cells.json")
    run(path, "yosys", "-qp", script)
    require(trace == replay(path, d, "mapped.v", rows), "synthesis changed the delivered sample")
    cells = json.loads((path/"cells.json").read_bytes())["modules"][d.top]["cells"]
    counts = Counter(c["type"] for c in cells.values() if c["type"] != "$scopeinfo")
    require(not any("LATCH" in k for k in counts), "unexpected latch")
    ff = sum(n for k, n in counts.items() if "DFF" in k)
    return dict(source=digest(path/"source"), bytes=(path/"source").stat().st_size,
                mapped=digest(path/"mapped.v"), trace=trace, ff=ff, mul=products,
                combinational=sum(counts.values())-ff)
