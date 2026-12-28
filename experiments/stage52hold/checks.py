"""Recheck pin direction, generated instances and injected source mistakes."""
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from ..stage33b.__main__ import run
from ..stage39c import require
from . import HERE, command, design, digest, replay
from .oracle import FAULTS


def sources(style):
    return {p.name: digest(p.read_bytes()) for p in sorted((HERE/style).glob("*.xdl"))}


def check_structure(top, params, style, exe):
    d = design(top, params)
    text = run(HERE/style, *command(exe, top, params), "--emit", "ir")
    graph = json.loads(text)
    definitions = graph.get("definitions", {top: graph})
    unit = definitions[top]
    w = params[-1]
    for side, ports in (("input", d.inputs), ("output", d.outputs)):
        actual = {name: signal["width"] for name, signal in unit["signals"].items()
                  if signal["direction"] == side and name != "clk"}
        require(actual == ports, (top, side, actual))
    domains = unit["domains"]
    require(list(domains) == ["default"] and domains["default"]["clock"] == "clk"
            and domains["default"]["edge"] == "rising", domains)
    reset = domains["default"]["reset"]
    require(reset["signal"] == "rst" and reset["mode"] == "sync" and reset["active_high"], reset)
    regs = {name: sig["width"] for name, sig in unit["signals"].items() if sig["role"] == "register"}
    require(regs == (dict(full=1, result=w+4, quiet=1) if top == "Peak" else dict(phase=2, active=w)), regs)
    children = unit.get("instances", {})
    require(not any(s["role"] == "register" for k, v in definitions.items()
                    if k != top for s in v["signals"].values()), "unexpected child state")
    if top == "Peak":
        wanted = (params[0]-1) if style == "native" else 6
        require(len(children) == wanted and len(definitions) == 1 + bool(wanted), children)
        require(len({v["definition"] for v in children.values()}) == int(bool(wanted)), children)
    else:
        require(not children and len(definitions) == 1, "unexpected hierarchy")
    if style == "native":
        if top == "Interlock":
            require(unit["signals"]["phase"]["layout"] == dict(name="Phase", width=2,
                    variants=["Idle", "Positive", "Negative"]), "wrong phase layout")
        interface = unit["interface_pins"]
        keys = {key for key in d.inputs | d.outputs if key.startswith(("cmd_", "src_", "dst_"))}
        require(keys == interface.keys(), interface)
        for name, port in interface.items():
            require(port["path"] == name.replace("_", ".", 1)
                    and port["role"] == ("source" if name.startswith("dst_") else "sink"), port)
    return dict(registers=regs, instances=len(children), definitions=len(definitions),
                nodes=len(unit["nodes"]), ir=digest(text.encode()))


def mutations(top, style):
    plain = style == "ordinary"
    if top == "Peak":
        return dict(
            equal=(("cat(alarm,", "cat(top >= src_limit,") if plain else
                   ("Reading(alarm = alarm,", "Reading(alarm = top >= src.limit,")),
            tag=(("cat(src_tag,", "cat(src_tag ^ 1,") if plain else
                 ("tag = src.tag,", "tag = src.tag ^ 1,")),
            stall=(" & space & !flush", " & !flush"),
            flush=("valid = full & !flush", "valid = full"),
        )
    return dict(
        gap=(" & oppose", " & 0"),
        trip=(("cleaned ^ (trip & cleaned)", "cleaned") if plain else
              ("remove(remove(cmd.mask, inhibit), trip)", "remove(cmd.mask, inhibit)")),
        reverse=(("cat(p, n)", "cat(n, p)") if plain else
                 ("pos_lines = p, neg_lines = n", "pos_lines = n, neg_lines = p")),
        blocked=("running = active != 0", "running = positive | negative"),
    )


def faults(style, top, params, programs):
    originals = {p.name: p.read_text() for p in (HERE/style).glob("*.xdl")}
    name = top+".xdl"
    results = {}
    with TemporaryDirectory() as directory:
        path = Path(directory)
        for file, text in originals.items():
            (path/file).write_text(text)
        for label, (a, b) in mutations(top, style).items():
            require(originals[name].count(a) == 1, label)
            altered = originals[name].replace(a, b)
            (path/name).write_text(altered)
            sample, phase, pin = FAULTS[top][label]
            record = results[label] = dict(source=digest(altered.encode()), failures={})
            for engine, exe in programs.items():
                failed = replay(path, exe, top, params, engine)
                error = failed["diagnostic"]
                match = re.search(rf"E_MISMATCH: sample {sample} phase={phase} signal={pin} "
                                  r"expected=(\d+) actual=(\d+)", error)
                require(failed["exit"] == 1 and match and match[1] != match[2], (label, error))
                record["failures"][engine] = error
            require(len(set(record["failures"].values())) == 1, "different first difference")
    return results
