"""SG13G2 measurement of explicitly registered priority selection."""
import json
import re
import shutil

from experiments.stage30c import HERE as REFERENCE
from experiments.stage30c.measure import READ, GENERIC, MAPPING, load, run
from xumi_tools.resources.synthesis import combinational_depth, mapped_counts
from xumi_tools.timing import REGISTER, mapping, require
from xumi_tools.timing.constraints import lower
from . import source
from .support import pairs


def export(work, compiler, width, radix, fused, fmt):
    (work/"Probe.xum").write_text(source(width, radix, fused))
    shutil.copyfile(REFERENCE/"probe.xumt", work/"probe.xumt")
    cmd = [compiler, "Probe.xum", "-P", f"W={width}", "--timing", "probe.xumt"]
    for kind, file in (("netmap", "map.json"), ("ir", "ir.json"), (fmt, "design.il")):
        (work/file).write_text(run(work, *cmd, "--emit", kind))
    meta = load(work/"map.json")
    verified = json.loads(run(work, *cmd, "--verify-map", "map.json", f"--verify-{fmt}", "design.il"))
    require(verified["ok"] and set(verified["verified"]) == {"map", fmt}
            and meta["timing"]["parameters"] == {"W": width}, "E_SNAPSHOT", verified)
    limits = lower(meta, load(work/"ir.json"), dict(input_transition_ns="0.1", output_load_pf="0.05"))
    (work/"design.sdc").write_text(limits.sdc)
    return meta, limits


def synth(work, width, radix, fused, meta, limits):
    expected = set(pairs(width, radix, fused))
    registers = {a for a, b in expected} & {b for a, b in expected}
    for name, script in (("raw", READ+"write_json raw.json\n"), ("generic", GENERIC), ("map", MAPPING)):
        (work/f"{name}.ys").write_text(script)
        log = run(work, "yosys", "-s", name+".ys")
        (work/f"{name}.log").write_text(log)
    generic = load(work/"generic.json")["modules"]["Probe"]["cells"]
    counts = mapped_counts(generic, {"state_bits": len(registers)})
    physical, resources = mapping.inspect(work, meta, limits)
    cells = load(work/"cells.json")["modules"]["Probe"]["cells"]
    logic = {k: c for k, c in cells.items() if c["type"] not in (REGISTER["cell"], "$scopeinfo")}
    area, = re.findall(r"Chip area for module .*?: ([\d.]+)", log)
    seq, = re.findall(r"used for sequential elements: ([\d.]+)", log)
    require(not re.search(r"Area for cell type (?!\$scopeinfo)", log), "E_AREA", "uncharacterized cell")
    measured = dict(flops=resources["registers"], comb_cells=len(logic),
                    comb_levels=combinational_depth(logic), histogram=resources["cells"],
                    area=area, state_area=seq)
    require(counts["flops"] == measured["flops"] == len(registers) and not counts["latches"],
            "E_STATE", f"expected {len(registers)} FF, got {counts} {measured}")
    aliases = {}
    for cell, names in resources["aliases"].items():
        row, = names
        aliases[cell] = row["signal"].removeprefix("Probe.")
    require(set(aliases.values()) == registers, "E_REG", set(aliases.values()) ^ registers)

    def logical(pin):
        return aliases[pin.partition("/")[0]] if "/" in pin else pin

    support = [(logical(a), logical(b)) for a, b in physical]
    require(len(support) == len(expected) and set(support) == expected, "E_SUPPORT",
            f"actual {len(support)} expected {len(expected)}, differences {sorted(set(support)^expected)[:4]}")
    return counts, measured, physical, support, aliases
