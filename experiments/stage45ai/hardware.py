"""Replay real submissions as RTL and direct netlists before and after generic synthesis."""
from collections import Counter
import json

from ..stage33b.__main__ import digest, run
from ..stage39c import require
from ..stage39c.hardware import READ, bench, check, pack
from .grade import command
from .hidden import design, vectors

FORMATS = ("sv", "v", "rtlil", "gates")


def replay(work, d, source, rows):
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", source, "tb.sv", log="compile.log")
    require(not (work/"compile.log").read_bytes(), "unexpected HDL warning")
    return check(d, rows, run(work, "vvp", "sim"))


def hardware(work, task, p, compiler, fmt):
    d = design(task[0], p)
    rows, _ = vectors(task[0], p)
    path = work/(str(p)+"-"+fmt)
    path.mkdir()
    run(work, *command(task, compiler, p), "--emit", fmt, "-o", path/"source")
    (path/"tb.sv").write_text(bench(d))
    (path/"pins.txt").write_text("".join(pack(d.inputs, row["inputs"])+"\n" for row in rows))
    raw = "source"
    if fmt in ("rtlil", "gates"):
        run(path, "yosys", "-qp", "read_rtlil source; write_verilog -noattr raw.v")
        raw = "raw.v"
    run(path, "iverilog", "-g2012" if fmt == "sv" else "-g2001", "-tnull", raw)
    trace = replay(path, d, raw, rows)
    script = (READ.get(fmt, "read_rtlil source")+f"; synth -top {d.top} -flatten -noabc; "
              "check -assert; write_verilog -noattr mapped.v; write_json cells.json")
    run(path, "yosys", "-qp", script)
    require(trace == replay(path, d, "mapped.v", rows), "synthesis changed behavior")
    cells = json.loads((path/"cells.json").read_bytes())["modules"][d.top]["cells"]
    counts = Counter(c["type"] for c in cells.values() if c["type"] != "$scopeinfo")
    ff = sum(n for k, n in counts.items() if "DFF" in k)
    expected = (sum(d.outputs.values()) if task[0] == "a" else 16 + 2*d.inputs["amount"])
    require(ff == expected and not any("LATCH" in k for k in counts), counts)
    return dict(source=digest(path/"source"), mapped=digest(path/"mapped.v"), trace=trace,
                ff=ff, combinational=sum(counts.values())-ff)
