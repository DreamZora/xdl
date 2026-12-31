"""Build each engineering probe from the real Stage 10 source, then run OpenSTA."""
from pathlib import Path
import json
import re
import shutil

from ...project_manifest.__main__ import digest as identity
from ...stage7d.measure import digest, version
from ...stage10 import FORMATS
from ...stage10.analyze import TCL, endpoints
from ...stage10.build import libraries, map_design, prepare
from ...stage10.constraints import ns
from ...syntax.verify_rtl import run
from . import MODES, OTHER, REVIEW, TARGET, bind, inputs, modes

# Intended review for each deliberately damaged export. No automatic
# exception is added to a normal build based on timing violations.
FAULTS = {
    "missing_margin": "uncertainty", "swapped": "uncertainty",
    "missing_min": "budget", "reverse": "budget", "masked_budget": "budget",
    "wrong_launch": "static", "wrong_capture": "static",
    "cut_both": "static", "cut_group": "static",
    "no_hold": "multi", "wrong_hold": "multi", "flip_ref": "multi",
}


def scenarios(review, aliases):
    commands = {name: spec["commands"] for name, spec in review.items()}
    margin, budget, cut, multi = (commands[k] for k in ("uncertainty", "budget", "static", "multi"))
    scope = bind(aliases, TARGET)
    a, b = (aliases[n] for n in TARGET)
    reverse = f"-from [get_cells {{{b['cell']}}}] -to [get_pins {{{a['capture']}}}]"
    faults = dict(
        missing_margin=margin[:1],
        swapped=[margin[0].replace("setup", "hold"), margin[1].replace("hold", "setup")],
        missing_min=budget[:1],
        reverse=[line.replace(scope, reverse) for line in budget],
        masked_budget=budget + cut,
        wrong_launch=[cut[0].replace(scope, bind(aliases, OTHER))],
        wrong_capture=[cut[0].replace(scope, bind(aliases, ("left[0]", "total[3]")))],
        cut_both=[cut[0].replace(" -setup", "")],
        cut_group=["set_false_path -setup -to " + scope.split(" -to ")[1]],
        no_hold=multi[:1],
        wrong_hold=[multi[0], multi[1].replace("-start 2 ", "-start 1 ")],
        flip_ref=[multi[0].replace("-end", "-start"), multi[1].replace("-start", "-end")],
    )
    if faults.keys() != FAULTS.keys():
        raise ValueError("changed fault inventory")
    return dict(base=[], **commands, **faults)


def execute(work, mapping, corner, config, tag, commands, state):
    """A new process per scenario. Save the actual SDC as written back by STA."""
    original = (work.parent / "base.sdc").read_text()
    stem = corner + "-" + tag
    lib = work.parent / f"sg13g2_stdcell_{corner}.lib"
    if digest(work/"mapped.v") != mapping["netlist"] or digest(lib) != state["liberty"][corner]:
        raise ValueError("E_STALE changed netlist or library")
    sdc = work/f"{stem}.sdc"
    sdc.write_text(original + "".join(line+"\n" for line in commands))
    pins = " ".join(f"{{{a}}} {{{b}}}" for a, b in endpoints(mapping["aliases"]))
    token = identity([state["inputs"], state["liberty"][corner], digest(TCL), mapping,
                      state["review"], corner, tag, config, digest(sdc)])
    program = (f"puts {{INPUT {token}}}\nset transition {ns(config['input_transition_ns'])}\n"
               f"set load {ns(config['output_load_pf'])}\nset pairs {{{pins}}}\n"
               f"set library ../{lib.name}\nset sdc {sdc.name}\n" + TCL.read_text()
               + f"\nwrite_sdc {stem}.readback.sdc\n")
    (work/f"{stem}.tcl").write_text(program)
    log = run(work, "sta", "-no_init", "-no_splash", "-exit", f"{stem}.tcl")
    path = work/f"{stem}.log"
    path.write_text(log)
    if "Error:" in log or "Warning:" in log:
        raise ValueError(f"E_TOOL {path}: {log[:500]}")
    # Exclude the write_sdc timestamp, retain all P1 statements in canonical
    # whitespace and compare them independently of report_checks.
    saved = (work/f"{stem}.readback.sdc").read_text()
    actual = [" ".join(line.split()) for line in re.sub(r"\\\n\s*", " ", saved).splitlines()
              if line.startswith(("set_multicycle_path", "set_min_delay", "set_max_delay",
                                  "set_false_path", "set_clock_uncertainty"))]
    return dict(token=token, lines=sorted(actual), log=digest(path), sdc=digest(sdc))


def generate(root, binary, libs):
    tools = {}
    for name, arg in (("sta", "-version"), ("yosys", "-V"), ("iverilog", "-V"), ("vvp", "-V")):
        if not shutil.which(name):
            raise ValueError(f"E_TOOL missing {name}")
        tools[name] = version(name, arg)
    abc = shutil.which("yosys-abc")
    if not abc:
        raise ValueError("E_TOOL missing yosys-abc")
    tools.update(abc=digest(Path(abc)), xumi=version(binary, "--version"), compiler=digest(binary))
    work, target, project, metadata = prepare(root/"project", binary)
    cfg = target.toolchain.config
    if tools["sta"] != cfg["sta_version"]:
        raise ValueError("E_TOOL unsupported OpenSTA report version")
    source = libraries(libs, target.device.config)
    for lib in source.values():
        shutil.copyfile(lib, work/lib.name)
    views = libraries(work, target.device.config)
    state = dict(inputs=project, tools=tools, review=digest(REVIEW), modes=digest(MODES),
                 liberty={name: digest(v) for name, v in views.items()}, formats={})
    for fmt in FORMATS:
        mapping = map_design(work, fmt, views[target.device.config["map_corner"]],
                             metadata, target.primitive.config)
        review = inputs(mapping["aliases"])
        scenes = scenarios(review, mapping["aliases"])
        record = dict(mapping=mapping, review=review, modes=modes(work/fmt), runs={})
        state["formats"][fmt] = record
        for corner in views:
            record["runs"][corner] = {
                tag: execute(work/fmt, mapping, corner, cfg, tag, commands, state)
                for tag, commands in scenes.items()
            }
    if digest(binary) != tools["compiler"] or digest(REVIEW) != state["review"] or digest(MODES) != state["modes"]:
        raise ValueError("E_STALE changed binary or review inputs")
    (root/"index.json").write_text(json.dumps(state, indent=2, sort_keys=True)+"\n")
    return state
