"""Replay both edges of each observation and map independently per output."""
from collections import Counter
import json

from ..stage33b.__main__ import digest, run
from ..stage39c.hardware import bench, check, pack, READ
from . import require

SEEDS = tuple(range(41, 48))


def pinout(d):
    # Fixed HX1K-TQ144 sites for virtual comparisons, no external board.
    pins = [21, 112, 113, 114, 115, 116, 117, 118, 119, 120, 121, 122,
            87, 88, 90, 91, 94, 95, 96, 97, 128, 129, 1, 2, 3, 4, 7, 8, 9, 10]
    names = ["clk"]
    for port, size in (d.inputs | d.outputs).items():
        names.extend([port] if size == 1 else [f"{port}[{i}]" for i in range(size)])
    require(len(set(pins)) == len(pins) >= len(names), "pin count")
    return "".join(f"set_io {port} {pin}\n" for port, pin in zip(names, pins))


def replay(work, design, rows, source, model=None):
    args = ["-DNO_ICE40_DEFAULT_ASSIGNMENTS", model] if model else []
    warnings = "mapped.err" if model else "raw.err"
    run(work, "iverilog", "-g2012", "-o", "sim", "-s", "tb", *args, source, "tb.sv", log=warnings)
    require(not (work/warnings).read_bytes(), (work/warnings).read_text()[:500])
    return check(design, rows, run(work, "vvp", "sim"))


def evaluate(work, d, fmt, source, rows, base, model):
    work.mkdir()
    (work/"source").write_text(source)
    (work/"tb.sv").write_text(bench(d))
    (work/"pins.txt").write_text("".join(pack(d.inputs, r["inputs"])+"\n" for r in rows))
    (work/"pins.pcf").write_text(pinout(d))
    raw = "source"
    if fmt in ("rtlil", "gates"):
        run(work, "yosys", "-qp", "read_rtlil source; write_verilog -noattr raw.v")
        raw = "raw.v"
    run(work, "iverilog", "-g2012" if fmt == "sv" else "-g2001", "-tnull", raw)
    trace = replay(work, d, rows, raw)
    script = (READ.get(fmt, "read_rtlil source") + f"; synth_ice40 -device hx -top {d.top} "
              "-json mapped.json; check -assert; write_verilog -noattr mapped.v")
    (work/"map.log").write_text(run(work, "yosys", "-p", script, log="map.err"))
    cells = json.loads((work/"mapped.json").read_bytes())["modules"][d.top]["cells"]
    counts = Counter(c["type"] for c in cells.values() if c["type"] != "$scopeinfo")
    require(sum(n for k, n in counts.items() if k.startswith("SB_DFF")) == sum(d.outputs.values()),
            f"unexpected flip-flop count: {counts}")
    require(replay(work, d, rows, "mapped.v", model) == trace, "mapped pins changed")
    results = []
    for seed in SEEDS:
        name = f"seed{seed}"
        run(work, *base, "--json", "mapped.json", "--pcf", "pins.pcf", "--freq", "50",
            "--seed", str(seed), "--placer", "heap", "--router", "router1",
            "--report", name+".json", log=name+".log")
        report = json.loads((work/(name+".json")).read_bytes())
        (clock, timing), = report["fmax"].items()
        require(clock.startswith("clk$") and timing["achieved"] >= timing["constraint"] == 50,
                "unconstrained or timing violation")
        results.append([report["utilization"]["ICESTORM_LC"]["used"], round(timing["achieved"], 3)])
    return dict(bytes=len(source.encode()), source=digest(work/"source"), pins=digest(work/"pins.pcf"),
                trace=trace, cells=counts, route=results)
