"""Separate Xumi snapshot, generic measurement, Liberty mapping and full OpenSTA queries."""

import json
import re
import shutil
import subprocess

from xumi_tools.project import digest
from xumi_tools.resources.synthesis import combinational_depth, mapped_counts
from xumi_tools.timing import LIBRARIES, REGISTER, TYPICAL, mapping, opensta, require
from xumi_tools.timing.constraints import lower
from . import HERE, oracle, pairs, source, vectors

READ = "read_rtlil design.il\nhierarchy -check -top Probe\n"
SYNTH = READ+"synth -top Probe -flatten -noabc\ncheck -assert\nscc -expect 0\n"
GENERIC = SYNTH+"write_json generic.json\n"
MAPPING = SYNTH+"""dfflibmap -liberty map.lib
abc -exe yosys-abc -liberty map.lib
clean
rename -enumerate -pattern g%
write_verilog -noattr -simple-lhs mapped.v
read_liberty -lib -ignore_miss_func map.lib
hierarchy -check -top Probe
write_json cells.json
stat -liberty map.lib -top Probe
"""


def run(work, *args):
    proc = subprocess.run(args, cwd=work, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, timeout=240)
    require(proc.returncode == 0, "E_TOOL", f"{args[0]} returned {proc.returncode}: {proc.stdout[-800:]}")
    return proc.stdout


def load(path):
    return json.loads(path.read_bytes())


def export(work, compiler, name, width, fmt, *, design=None):
    (work/"XFirstOne.xum").write_text(source(name, width) if design is None else design)
    for file in ("Probe.xum", "probe.xumt", "bench.sv"):
        shutil.copyfile(HERE/file, work/file)
    cmd = [compiler, "Probe.xum", "--lib", "XFirstOne.xum", "-P", f"W={width}", "--timing", "probe.xumt"]
    for kind, file in (("netmap", "map.json"), ("ir", "ir.json"), (fmt, "design.il")):
        (work/file).write_text(run(work, *cmd, "--emit", kind))
    meta = load(work/"map.json")
    checked = json.loads(run(work, *cmd, "--verify-map", "map.json", f"--verify-{fmt}", "design.il"))
    require(checked["ok"] and set(checked["verified"]) == {"map", fmt}
            and meta["timing"]["parameters"] == {"W": width}, "E_SNAPSHOT", checked)
    limits = lower(meta, load(work/"ir.json"), dict(input_transition_ns="0.1", output_load_pf="0.05"))
    (work/"design.sdc").write_text(limits.sdc)
    return meta, limits


def synth(work, width, meta, limits, observe, *, mapping_script=MAPPING):
    # Only the sensitivity control adds inspection in the mapping process.
    raw = READ+"write_json raw.json\n"
    script = mapping_script.replace(READ, raw, 1) if observe else mapping_script
    for name, commands in (("raw", raw), ("generic", GENERIC), ("map", script)):
        (work/f"{name}.ys").write_text(commands)
        log = run(work, "yosys", "-s", name+".ys")
        (work/f"{name}.log").write_text(log)
    generic = load(work/"generic.json")["modules"]["Probe"]["cells"]
    counts = mapped_counts(generic, {"state_bits": 2*width+2})
    physical, resources = mapping.inspect(work, meta, limits)
    cells = load(work/"cells.json")["modules"]["Probe"]["cells"]
    logic = {k: c for k, c in cells.items() if c["type"] not in (REGISTER["cell"], "$scopeinfo")}
    area, = re.findall(r"Chip area for module .*?: ([\d.]+)", log)
    seq, = re.findall(r"used for sequential elements: ([\d.]+)", log)
    require(not re.search(r"Area for cell type (?!\$scopeinfo)", log), "E_AREA", "uncharacterized cell")
    measured = dict(flops=resources["registers"], comb_cells=len(logic),
                    comb_levels=combinational_depth(logic), histogram=resources["cells"],
                    area=area, state_area=seq)
    require(counts["flops"] == measured["flops"] == 2*width+2 and not counts["latches"],
            "E_STATE", f"{width} bits: {counts} {measured}")
    aliases = {}
    for cell, names in resources["aliases"].items():
        row, = names
        aliases[cell] = row["signal"].removeprefix("Probe.")

    def logical(pin):
        return aliases[pin.partition("/")[0]] if "/" in pin else pin

    support = [(logical(a), logical(b)) for a, b in physical]
    expected = set(pairs(width))
    require(len(support) == len(expected) and set(support) == expected, "E_SUPPORT",
            f"actual {len(support)} expected {len(expected)}, differences {sorted(set(support)^expected)[:4]}")
    return counts, measured, physical, support, aliases


def replay(work, width):
    text = []
    for value in vectors(width):
        selected, valid, many = oracle(value, width)
        text.append(f"{value:x} {selected:x} {valid} {many}\n")
    (work/"vectors.txt").write_text("".join(text))
    run(work, "yosys", "-q", "-p", "read_liberty -ignore_miss_func map.lib; write_verilog -noattr cells.v")
    run(work, "iverilog", "-g2001", "-tnull", "cells.v", "mapped.v")
    run(work, "iverilog", "-g2012", "-s", "bench", f"-Pbench.W={width}", "-o", "sim",
        "cells.v", "mapped.v", "bench.sv")
    require(run(work, "vvp", "sim").strip() == f"checked {len(text)}", "E_REPLAY", width)
    return len(text)


def summarize(view, aliases):
    def pin(name):
        return aliases[name.split("/")[0]] if "/" in name else name

    result = dict(observed=view["observed"])
    for mode in ("min", "max"):
        group = view[mode]
        point = group["worst"]
        result[mode] = dict(violations=group["violations"], start=pin(point["start"]), end=pin(point["end"]),
                            slack_ns=point["slack_ns"], arrival_fs=point["arrival_fs"], required_fs=point["required_fs"])
    return result


def analyze(work, corner, limits, physical, support, aliases, inputs, fault):
    token, program = opensta.program("Probe", limits, physical, [inputs, corner, fault])
    sdc = limits.sdc
    if fault:
        a, b = physical[support.index(("entry[0]", f"picked[{inputs['width']-1}]"))]
        sdc += f"set_false_path -from [get_cells {a.partition('/')[0]}] -to [get_pins {b}]\n"
    (work/"design.sdc").write_text(sdc)
    label = "cut" if fault else corner
    (work/f"{label}.tcl").write_text(program)
    log = run(work, "sta", "-no_init", "-no_splash", "-exit", label+".tcl")
    (work/f"{label}.log").write_text(log)
    if fault:
        (work/"cut.sdc").write_text(sdc)
        (work/"design.sdc").write_text(limits.sdc)
        require(log.count("MISSING") == 2, "E_FAULT", f"{a} -> {b}")
        try:
            opensta.parse(log, token, corner, limits, aliases, physical)
        except ValueError as exc:
            require(str(exc).startswith("E_COVERAGE:") and f"{a} -> {b}" in str(exc), "E_FAULT", exc)
            return dict(missing=2, diagnostic=str(exc))
        raise ValueError("accepted the missing min/max checks")
    view = opensta.parse(log, token, corner, limits, aliases, physical)
    rows = ["start\tend\tmode\tarrival_fs\trequired_fs\tslack_ns"]
    for i, point in enumerate(view["checks"]):
        start, end = support[i//2]
        rows.append("\t".join([start, end, point["mode"], str(point["arrival_fs"]),
                               str(point["required_fs"]), point["slack_ns"]]))
    file = work/(corner+".tsv")
    file.write_text("\n".join(rows[:1]+sorted(rows[1:]))+"\n")
    return summarize(view, aliases) | dict(table_sha256=digest(file))


def measure(work, compiler, models, name, width, fmt, observe, *,
            design=None, mapping_script=MAPPING, abc_constraints=None):
    work.mkdir()
    meta, limits = export(work, compiler, name, width, fmt, design=design)
    (work/"map.lib").write_bytes(models[TYPICAL])
    if abc_constraints is not None:
        (work/"abc.constr").write_text(abc_constraints)
    generic, mapped, physical, support, aliases = synth(work, width, meta, limits, observe,
                                                       mapping_script=mapping_script)
    count = replay(work, width)
    inputs = dict(name=name, width=width, fmt=fmt, model=LIBRARIES,
                  sha256={k: digest(work/k) for k in ("XFirstOne.xum", "Probe.xum", "probe.xumt",
                            "design.il", "design.sdc", "generic.ys", "map.ys", "mapped.v", "vectors.txt", "bench.sv")})
    if abc_constraints is not None:
        inputs["sha256"]["abc.constr"] = digest(work/"abc.constr")
    views = {}
    for corner in ((TYPICAL,) if observe else LIBRARIES):
        (work/"view.lib").write_bytes(models[corner])
        views[corner] = analyze(work, corner, limits, physical, support, aliases, inputs, False)
    cut = None
    if width == 32 and fmt == "gates":
        (work/"view.lib").write_bytes(models[TYPICAL])
        cut = analyze(work, TYPICAL, limits, physical, support, aliases, inputs, True)
    return dict(**inputs, vectors=count, generic=generic, mapped=mapped, views=views, cut=cut)
