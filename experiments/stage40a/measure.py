"""Isolated SG13G2 mapping, replay and timing of the original two-cycle Probe."""
import re

from xumi_tools.project import digest
from xumi_tools.resources.synthesis import combinational_depth, mapped_counts
from xumi_tools.timing import REGISTER, TYPICAL, mapping, require
from ..stage30c.measure import GENERIC, READ, analyze, load, run
from ..stage35a import DRIVE, script
from ..stage35b.__main__ import negative
from ..stage35b.measure import export
from ..stage35b.replay import replay
from ..stage35b.support import pairs
from . import WIDTH, RADIX, DELAY, source
from .paths import SLOW, trace


def synth(work, meta, limits, profile):
    edges = set(pairs(WIDTH, RADIX, True))
    state = {a for a, _ in edges} & {b for _, b in edges}
    if profile != "base":
        (work/"abc.constr").write_text(DRIVE)
    for name, text in (("raw", READ+"write_json raw.json\n"), ("generic", GENERIC), ("map", script(profile))):
        (work/f"{name}.ys").write_text(text)
        log = run(work, "yosys", "-s", name+".ys")
        (work/f"{name}.log").write_text(log)
    if profile != "base":
        for line in ('Setting driving cell to be "sg13g2_buf_1".', 'Setting output load to be 1.419540.',
                     '+ buffer', '+ upsize', '+ dnsize'):
            require(line in log, "E_PROFILE", line)
    generic = mapped_counts(load(work/"generic.json")["modules"]["Probe"]["cells"], {"state_bits": len(state)})
    physical, resources = mapping.inspect(work, meta, limits)
    aliases = {}
    for cell, names in resources["aliases"].items():
        row, = names
        aliases[cell] = row["signal"].removeprefix("Probe.")
    require(set(aliases.values()) == state, "E_REG", set(aliases.values()) ^ state)
    require(generic["flops"] == resources["registers"] == len(state) == 205
            and not generic["latches"], "E_STATE", work)

    def logical(pin):
        return aliases[pin.partition("/")[0]] if "/" in pin else pin

    support = [(logical(a), logical(b)) for a, b in physical]
    require(len(support) == len(edges) and set(support) == edges, "E_SUPPORT", set(support) ^ edges)
    cells = load(work/"cells.json")["modules"]["Probe"]["cells"]
    logic = {k: c for k, c in cells.items() if c["type"] not in (REGISTER["cell"], "$scopeinfo")}
    area, = re.findall(r"Chip area for module .*?: ([\d.]+)", log)
    seq, = re.findall(r"used for sequential elements: ([\d.]+)", log)
    require(not re.search(r"Area for cell type (?!\$scopeinfo)", log), "E_AREA", "uncharacterized cell")
    mapped = dict(flops=resources["registers"], comb_cells=len(logic), comb_levels=combinational_depth(logic),
                  histogram=resources["cells"], area=area, state_area=seq)
    return generic, mapped, physical, support, aliases


def prove_mapped(work, broken):
    # The RTLIL miter is run separately by stage35b.replay. Check the actual
    # mapped circuit again, with an optional dropped MSB at its input.
    check = "check.v"
    options = "-verify"
    if broken:
        text = (work/check).read_text()
        original = "Probe dut(clk, req,"
        require(text.count(original) == 1, "E_MITER", work)
        check = "drop.v"
        (work/check).write_text(text.replace(original, "Probe dut(clk, {1'b0, req[W-2:0]},"))
        options = "-falsify -set-at 1 req 65'h10000000000000000 -show-inputs"
    proof = (f"read_verilog cells.v mapped.v reference.v {check}\n"
             "hierarchy -check -top Check\nproc\nflatten\nopt\ncheck -assert\n"
             f"sat -seq 4 -prove-skip 3 -prove mismatch 0 -timeout 45 {options} Check\n")
    (work/(check+".ys")).write_text(proof)
    log = run(work, "yosys", "-s", check+".ys")
    (work/(check+".log")).write_text(log)
    result = "model found: FAIL!" if broken else "no model found: SUCCESS!"
    require("SAT proof finished - "+result in log, "E_PROOF", work)
    return "witness" if broken else "proved"


def measure(work, compiler, models, reference, profile):
    work.mkdir()
    fmt = reference["fmt"]
    meta, limits = export(work, compiler, WIDTH, RADIX, True, fmt)
    require((work/"Probe.xum").read_text() == source(), "E_SOURCE", work)
    (work/"map.lib").write_bytes(models[TYPICAL])
    generic, mapped, physical, support, aliases = synth(work, meta, limits, profile)
    tests = replay(work, compiler, WIDTH, RADIX, True, DELAY, fmt)
    proof = prove_mapped(work, False)
    dropped = prove_mapped(work, True)
    files = ["cells.v", "drop.v", "check.v.ys", "drop.v.ys", "design.il.ys", "early.il", "early.il.ys"]
    if profile != "base":
        files.append("abc.constr")
    hashes = {name: digest(work/name) for name in [*reference["sha256"], *files]}
    for name, old in reference["sha256"].items():
        if profile == "base" or name not in ("map.ys", "mapped.v"):
            require(hashes[name] == old, "E_DRIFT", f"{work} {name}")
    data = dict(width=WIDTH, fmt=fmt, radix=RADIX, fused=True, latency=DELAY, profile=profile, sha256=hashes)
    views = {}
    for corner, model in models.items():
        (work/"view.lib").write_bytes(model)
        views[corner] = analyze(work, corner, limits, physical, support, aliases, data, False)
    (work/"view.lib").write_bytes(models[TYPICAL])
    cut = negative(work, limits, physical, support, aliases, data)
    row = dict(**data, **tests, pairs=len(physical), generic=generic, mapped=mapped, views=views, cut=cut,
               mapped_proof=proof, dropped_msb=dropped)
    for key, old in reference.items():
        if key != "sha256" and (profile == "base" or key not in ("mapped", "cut", "views")):
            require(row[key] == old, "E_DRIFT", f"{work} {key}")
    row["slow_setup"] = {key: trace(work, physical, support, view["views"][SLOW]["max"])
                         for key, view in (("base_pair", reference), ("worst", row))}
    return row
