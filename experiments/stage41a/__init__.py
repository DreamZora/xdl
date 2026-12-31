"""Trace a single-clock caller between actual data pins and ports."""
from pathlib import Path
import re

from xumi_tools.project import digest
from xumi_tools.timing import LIBRARIES, TYPICAL, mapping, require
from xumi_tools.timing.constraints import lower
from ..stage30c.measure import GENERIC, READ, load, run
from ..stage35a import DRIVE, script
from ..stage40b import HERE as PREVIOUS
from ..stage40b.project import group

HERE = Path(__file__).resolve().parent
DISPATCH = ("Dispatch", "Probe.xum", "L")
RADICES = {2: "8x9", 3: "8"}
INPUTS = "rst cancel offer req tag_in ready_out"
OUTPUTS = "ready_in present tag_out grant nonempty multiple inflight buffered"
BACKPRESSURE = ("ready_out", "ready_in")


def budgets(top, inputs, outputs):
    lines = [f"timing for {top} {{", "    clock clk = 2ns"]
    for kind, names, delay in (("input", inputs, "min 0.1ns max 0.2ns"),
                               ("output", outputs, "min -0.05ns max 0.15ns")):
        lines.extend(f"    {kind} {name} relative rising(clk) {delay}" for name in names.split())
    return "\n".join([*lines, "}", ""])


def dispatch(work, lag, source=PREVIOUS/"Dispatch.xum"):
    actual, core = group(RADICES[lag])
    require(actual == lag, "E_LAG", lag)
    (work/"Dispatch.xum").write_bytes(source.read_bytes())
    (work/"Probe.xum").write_text(core)
    (work/"io.xumt").write_text(budgets("Dispatch", INPUTS, OUTPUTS))
    return DISPATCH


def libraries(root):
    models = {}
    for corner, expected in LIBRARIES.items():
        path = root / f"sg13g2_stdcell_{corner}.lib"
        require(digest(path) == expected, "E_LIBRARY", path)
        models[corner] = path.read_bytes()
    return models


def export(work, compiler, info, lag, fmt):
    top, child, parameter = info
    cmd = [compiler, top+".xum", "--lib", child, "-P", f"{parameter}={lag}", "--timing", "io.xumt"]
    for target, name in (("netmap", "map.json"), ("ir", "ir.json"), (fmt, "design.il")):
        run(work, *cmd, "--emit", target, "-o", name)
    checked = run(work, *cmd, "--verify-map", "map.json", f"--verify-{fmt}", "design.il")
    (work/"checked.json").write_text(checked)
    meta, checked = load(work/"map.json"), load(work/"checked.json")
    require(checked["ok"] and set(checked["verified"]) == {"map", fmt}
            and meta["timing"]["parameters"] == {parameter: lag}, "E_SNAPSHOT", checked)
    limits = lower(meta, load(work/"ir.json"), dict(input_transition_ns="0.1", output_load_pf="0.05"))
    (work/"design.sdc").write_text(limits.sdc)
    return meta, limits


def synth(work, meta, limits, models):
    top = meta["top"]
    (work/"map.lib").write_bytes(models[TYPICAL])
    (work/"abc.constr").write_text(DRIVE)
    for key, recipe in (("raw", READ+"write_json raw.json\n"), ("generic", GENERIC), ("map", script("size"))):
        (work/f"{key}.ys").write_text(recipe.replace("Probe", top))
        log = run(work, "yosys", "-s", key+".ys")
        (work/f"{key}.log").write_text(log)
    for line in ('Setting driving cell to be "sg13g2_buf_1".', 'Setting output load to be 1.419540.',
                 '+ buffer', '+ upsize', '+ dnsize'):
        require(line in log, "E_PROFILE", line)
    area, = re.findall(r"Chip area for module .*?: ([\d.]+)", log)
    require(not re.search(r"Area for cell type (?!\$scopeinfo)", log), "E_AREA", "uncharacterized cell")
    physical, resources = mapping.inspect(work, meta, limits)
    return physical, resources, area
