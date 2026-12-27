"""Verify sources, mapped cells and physical pin traces from unpacked bitstreams."""

from collections import Counter
import json
import re
import shutil

from ..stage33b.__main__ import run, digest
from ..stage33b.audit import coverage, declarations, require
from ..stage36a.audit import elaborated
from .exercise import simulate

READ = {"sv": "read_verilog -sv j.sv", "v": "read_verilog j.v", "rtlil": "read_rtlil j.rtlil"}


def synthesis(out, case, fmt, model, expected):
    work = case/fmt
    work.mkdir()
    shutil.copyfile(case/("j."+fmt), work/("j."+fmt))
    shutil.copyfile(out/"stimulus.txt", work/"stimulus.txt")
    reader = READ[fmt]
    source = "j."+fmt
    if fmt == "rtlil":
        source = "original.v"
        run(work, "yosys", "-qp", reader+"; hierarchy -check -top Join; check -assert; "
            "write_verilog -noattr original.v")
    else:
        run(work, "iverilog", "-g2001" if fmt == "v" else "-g2012", "-s", "Join", "-tnull", source)
    raw = simulate(work, "pre", [source], expected)
    script = reader+"; synth_ice40 -top Join -device hx -json mapped.json; check -assert; write_verilog -noattr mapped.v"
    (work/"synth.log").write_text(run(work, "yosys", "-p", script, log="synth.err"))
    cells = json.loads((work/"mapped.json").read_bytes())["modules"]["Join"]["cells"]
    mapped = coverage(cells, model.read_text())
    post = simulate(work, "mapped", ["mapped.v", model], expected)
    active = elaborated(work/"mapped.vvp")
    require(active.pop("Join") == 1 and active == mapped, "mapped simulation omitted primitives")
    require(raw == post, "mapping changed behavior")
    return dict(trace=raw, mapped=mapped, netlist=digest(work/"mapped.v"))


def route(work, base, model, mapped, expected):
    shutil.copyfile(work.parent/"pins.pcf", work/"pins.pcf")
    run(work, *base, "--pcf", "pins.pcf", "--json", "mapped.json", "--seed", "41",
        "--placer", "heap", "--router", "router1", "--freq", "25", "--report", "timing.json",
        "--detailed-timing-report", "--write", "routed.json", "--asc", "pins.asc", log="route.log")
    run(work, "icepack", "pins.asc", "pins.bin")
    run(work, "iceunpack", "pins.bin", "decoded.asc")
    run(work, "icepack", "decoded.asc", "again.bin")
    require((work/"pins.bin").read_bytes() == (work/"again.bin").read_bytes(), "repack changed data")
    chip = run(work, "icebox_vlog", "-D", "-d", "tq144", "-l", "-n", "Chip", "decoded.asc",
               log="decode.log")
    require(not (work/"decode.log").read_text(), "decoder diagnostics")
    (work/"chip.v").write_text(declarations(chip))
    trace = simulate(work, "pins", ["-DSOCKET", "chip.v", model], expected)
    cells = json.loads((work/"routed.json").read_bytes())["modules"]["top"]["cells"]
    resources = dict(Counter(c["type"] for c in cells.values()))
    require(resources["SB_IO"] == 46 and set(resources) <= {
            "SB_IO", "SB_GB", "ICESTORM_LC", "ICESTORM_RAM"},
            "check changed mapping or pinout")
    blocks = mapped.get("SB_RAM40_4K", 0)
    require(resources.get("ICESTORM_RAM", 0) == blocks and elaborated(work/"pins.vvp") ==
            ({"SB_RAM40_4K": blocks} if blocks else {}), "block RAM coverage")
    locations = {c["attributes"]["NEXTPNR_BEL"] for c in cells.values()
                 if c["parameters"].get("DFF_ENABLE") == "1"}
    decoded = {f"X{x}/Y{y}/lc{i}" for x, y, i in
               re.findall(r"/\* FF\s+(\d+)\s+(\d+)\s+(\d+) \*/ always", chip)}
    require(locations and locations == decoded, "register sites in readback")
    timing = json.loads((work/"timing.json").read_bytes())
    for kind, count in resources.items():
        require(count == timing["utilization"][kind]["used"], f"wrong resource count {kind}")
    (clock,) = timing["fmax"]
    limits = timing["fmax"][clock]
    require(limits["constraint"] == 25 and limits["achieved"] >= 25, "clock failed")
    return dict(pins=trace, packed=resources, ff=len(locations), MHz=round(limits["achieved"], 3),
                bitstream=digest(work/"pins.bin"))
