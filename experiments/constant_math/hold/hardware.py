"""Replay each generated design before and after Yosys generic synthesis."""

from collections import Counter
import json

from experiments.stage33b.__main__ import run
from experiments.stage39c import require
from experiments.stage39c.hardware import READ, bench, expected, pack

FORMATS = ("sv", "v", "rtlil", "gates")


def replay(work, file, case):
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", file, "tb.sv", log="compile.log")
    require(not (work/"compile.log").read_text(), "unexpected Icarus warning")
    samples = run(work, "vvp", "sim").splitlines()
    for n, (want, got) in enumerate(zip(expected(case, case.rows), samples, strict=True)):
        require(got == want, f"{case.params} {file} sample {(n+1)//2+1}: {want} != {got}")


def hardware(work, args, case, fmt):
    source = run(work, *args, "--emit", fmt, "--no-source-comments")
    (work/"source").write_text(source)
    (work/"tb.sv").write_text(bench(case))
    (work/"pins.txt").write_text("".join(pack(case.inputs, row["inputs"])+"\n" for row in case.rows))
    raw = "source"
    if fmt in ("rtlil", "gates"):
        run(work, "yosys", "-qp", "read_rtlil source; write_verilog -noattr raw.v")
        raw = "raw.v"
    run(work, "iverilog", "-g2012" if fmt == "sv" else "-g2001", "-tnull", raw)
    replay(work, raw, case)
    script = (READ.get(fmt, "read_rtlil source") + f"; hierarchy -check -top {case.top}; "
              "proc; flatten; write_json raw.json; synth -flatten -noabc; "
              "check -assert; write_verilog -noattr mapped.v; write_json mapped.json")
    run(work, "yosys", "-qp", script)
    replay(work, "mapped.v", case)

    def cells(filename):
        module = json.loads((work/filename).read_bytes())["modules"][case.top]
        return Counter(c["type"] for c in module["cells"].values() if c["type"] != "$scopeinfo")

    forbid = {"$div", "$divfloor", "$mod", "$modfloor"}
    require(not (forbid & cells("raw.json").keys()), "hardware division or remainder")
    mapped = cells("mapped.json")
    require(not any("LATCH" in kind for kind in mapped), "unexpected latch")
    ff = sum(n for kind, n in mapped.items() if "DFF" in kind)
    return source, dict(bytes=len(source.encode()), ff=ff, logic=sum(mapped.values())-ff)
