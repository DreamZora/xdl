"""Generate, validate, map all four output formats, and check a combinational cycle."""
from pathlib import Path
import json
import re
import shutil

from experiments.legacy_release import ROOT as V1
from xumi_tools.expand.__main__ import build
from xumi_tools.topology import origin
from ..stage33b.__main__ import digest, run
from ..stage39c import require
from ..stage39c.project import encoded
from ..stage45a.project import verify_sim
from .oracle import trace

HERE = Path(__file__).resolve().parent
FORMATS = ("sv", "v", "rtlil", "gates")


def cycle(work, compiler):
    output = work/"Ring.xum"
    files = HERE/"Ring.xum.in", output
    env = dict(root=HERE, compiler=compiler, libs=[HERE/"Invert.xum"])
    build(*files, {}, **env)
    try:
        build(*files, dict(CLOSE=1), **env)
    except ValueError as exc:
        message = str(exc)
        (work/"cycle.log").write_text(message)
        sites = re.findall(r"Ring.xum.in:(\d+) \{'i': (\d+)\} \(generated line (\d+)\)", message)
        spans = sorted([int(line), int(i), int(n)] for line, i, n in sites)
        require("E_COMB_LOOP" in message and spans == [[9, 0, 2], [12, 1, 3], [12, 2, 4]], message)
    else:
        raise ValueError("combinational loop accepted")
    build(*files, {}, **env, check=True)
    return dict(diagnostic="E_COMB_LOOP", sites=spans, restored=digest(output))


def inject(work, files, top, command, jit):
    source = (HERE/files.name).read_text()
    if top == "Morph":
        old, new = "& p_${r}_${c[-1]}", "& p_${r}_${c}"
        expected, coord = "sample 5 phase=after signal=frame expected=0 actual=2", [0, 1]
    else:
        old, new = "${(lane+1)*W-1}, ${lane*W}", "${W-1}, 0"
        expected, coord = "sample 4 phase=after signal=packets expected=2531 actual=2275", [1]
    require(source.count(old) == 1, old)
    modified = work/"Fault.xum.in"
    modified.write_text(source.replace(old, new))
    dest = work/"Fault.xum"
    expansion = build(modified, dest, {}, root=work)
    change = source[:source.index(old)].count("\n")+1
    site, = [s for s in expansion.spans if s["coordinate"] == coord and s["line"] == change]
    require(origin(dest, site["start"], root=work) == site, "fault map")
    for exe, engine in ((command[0], "interpreter"), (jit, "orc")):
        run(work, exe, dest.name, *command[2:], "--sim", "rows.jsonl", "--engine", engine,
            status=1, log=engine+".err")
        message = (work/(engine+".err")).read_text()
        match = re.match(r"Fault.xum:(\d+):\d+: E_MISMATCH:", message)
        require(match and expected in message, message)
        effect = origin(dest, int(match[1]), root=work)
        require("drive " in modified.read_text().splitlines()[effect["line"]-1], effect)
    return dict(site=site, detected=effect, first=expected)


def verify_map(work, command, d, state, outputs, generated):
    run(work, *command, "--emit", "netmap", "-o", "map.json")
    report = json.loads((work/"map.json").read_text())
    ir = json.loads(run(work, *command, "--emit", "ir"))
    definitions = ir.get("definitions", {d.top: ir})
    actual = sum(s["width"] for name in report["paths"].values()
                 for s in definitions[name]["signals"].values() if s["role"] == "register")
    require(actual == state, "instance state count")
    verify = ["--verify-map", "map.json"]
    for fmt in FORMATS:
        output = work/("top."+fmt)
        output.write_text(outputs[fmt])
        verify.extend(["--verify-"+fmt, output.name])
    checked = json.loads(run(work, *command, *verify))
    require(checked["ok"] and set(checked["verified"]) == {"map", *FORMATS}, checked)
    mapped = 0
    if generated:
        definition = report["definitions"][d.top]
        source = work/command[1]
        require(report["sources"][source.name] == digest(source), "wrong direct source")
        for obj in [*definition["signals"].values(), *definition["instances"].values()]:
            location = origin(source, obj["source"]["line"], root=HERE)
            for fmt in FORMATS:
                anchor = obj[fmt]
                require(anchor["name"] in outputs[fmt].splitlines()[anchor["line"]-1], anchor)
            mapped += bool(location["coordinate"])
        require(mapped, "no mapped coordinates")
    return dict(state=actual, definitions=len(definitions), instances=len(report["paths"]),
                map=digest(work/"map.json"), coordinates=mapped)


def prepare(work, top, params, compiler, jit, hand=False, fault=False):
    work.mkdir()
    d, rows, counts, state = trace(top, params)
    source, template = work/(top+".xum"), HERE/(top+".xum.in")
    args, options = [], dict(root=HERE, compiler=compiler)
    if top == "Deskew":
        # Copy the logical library next to the experiment without changing its index.
        index = V1/"stdlib/std/queues.xum"
        (work/"std").mkdir()
        for name in [index.name, *re.findall(r'from "([^"]+)"', index.read_text())]:
            shutil.copyfile(index.parent/name, work/"std"/name)
        args = ["--library", "std.queues=std/queues.xum"]
        options["libraries"] = ["std.queues="+str(work/"std/queues.xum")]
    if hand:
        shutil.copyfile(HERE/source.name, source)
    else:
        build(template, source, params, **options)
        build(template, source, params, **options, check=True)
    (work/"rows.jsonl").write_text(encoded(rows))
    command = [compiler, source.name, *args]
    for exe, engine in ((compiler, "interpreter"), (jit, "orc")):
        text = run(work, exe, *command[1:], "--sim", "rows.jsonl", "--engine", engine,
                   "--batch-size", "31")
        verify_sim(list(map(json.loads, text.splitlines())), rows, engine)
    outputs = {fmt: run(work, *command, "--emit", fmt) for fmt in FORMATS}
    info = verify_map(work, command, d, state, outputs, not hand)
    if not hand:
        info["sidecar"] = digest(work/(source.name+".json"))
    if fault:
        info["fault"] = inject(work, template, top, command, jit)
    info.update(source=digest(source), params=params, samples=len(rows), counts=counts,
                vectors=digest(work/"rows.jsonl"), lines=len(source.read_text().splitlines()))
    return info, outputs, d, rows
