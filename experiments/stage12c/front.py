"""Keep old outcomes frozen. Only a let annotation opts in to new behavior."""
import json
from pathlib import Path
import re

from ..round2.names import runner as names
from ..round2.widths import front
from ..round3.scaling.execute import files_for
from ..stage5.runner import edit
from ..stage7a.runner import invoke, success


def location(error):
    return {k: v for k, v in error.items() if k != "message"}


def reject(work, binary, text, *args):
    (work / "input.xum").write_text(text)
    return front.rejection(invoke(work, [binary, "input.xum", *args], "--emit", "ir"), text)


def types(work, args):
    archive = Path(front.__file__).with_name("results.json")
    frozen = json.loads(archive.read_text())["diagnostics"]
    results = {}
    for name, binding, code, token in front.CASES:
        source = front.probe(binding)
        old = reject(work, args.baseline, source)
        new = reject(work, args.compiler, source)
        if frozen[name]["original"] != old or location(old) != location(new):
            raise ValueError(f"{name} changed the original rejection: {old} -> {new}")
        if name == "untyped" and "typed branch" not in new["message"]:
            raise ValueError(new)
        result = invoke(work, [args.candidate, "input.xum"], "--emit", "ir")
        # The historical trial also recognized suffixes. This one rejects the
        # first suffixed token even when the enclosing declaration is typed.
        suffix = re.search(r"\b\d[\d_]*[su]\w*", binding)
        if suffix:
            code, token = "E_SYNTAX", suffix.group()
        if code:
            candidate = front.rejection(result, source)
            if (candidate["code"], candidate["token"], candidate["line"]) != (code, token, 2):
                raise ValueError(f"{name}: wrong error {candidate}")
        else:
            wire = json.loads(success(result))["signals"]["v"]
            if (wire["type"], wire["role"]) != ("uint[8]", "wire"):
                raise ValueError(wire)
            candidate = wire["type"]
        results[name] = dict(binding=binding, baseline=old, default=new, candidate=candidate)

    typed = files_for("typed", 4, False)["Strip.xum"]
    for key, source, width, code, token in [
        ("stale", edit(typed, "stride: uint[W]", "stride: uint[4]"), 5, "E_TYPE", "+%"),
        ("bias", edit(typed, "2045", "2048"), 4, "E_RANGE", "2048"),
        ("stride", typed, 2, "E_RANGE", "5"),
    ]:
        error = reject(work, args.candidate, source, "-P", f"W={width}")
        if (error["code"], error["token"]) != (code, token):
            raise ValueError(error)
        results[key] = dict(candidate=error, width=width)
    return results


def reserved(work, args):
    results = {}
    cases = [(key, names.load(key), *case[:4]) for key, case in names.CASES.items()]
    strip = files_for("explicit", 4, False)["Strip.xum"]
    cases.extend([("step", strip, "advance_in", "step", 3, 36),
                  ("pos", strip, "phase_q", "pos", 8, 13)])
    (work / "CordicShift.xum").write_text(names.load("dsp/CordicShift"))
    for key, text, original, word, line, column in cases:
        libs = ["--lib", "CordicShift.xum"] if key == "dsp/Cordic" else []
        bad = names.conflict(text, original, word)
        old = reject(work, args.baseline, bad, *libs)
        new = reject(work, args.compiler, bad, *libs)
        if (location(old) != location(new) or new != reject(work, args.candidate, bad, *libs)
                or (new["line"], new["column"], new["code"], new["token"])
                != (line, column, "E_NAME", word) or f"'{word}_data'" not in new["message"]):
            raise ValueError(f"{key}: wrong hint {old} -> {new}")
        # Rename only in the isolated fixture. Compare graphs modulo the one
        # binding and the columns that moved with it.
        graphs = []
        for spelling in (original, word + "_data"):
            (work / "input.xum").write_text(names.conflict(text, original, spelling))
            result = invoke(work, [args.compiler, "input.xum", *libs], "--emit", "ir")
            ir = json.loads(success(result))
            graphs.append(names.normalized(ir, spelling, ir["top"] if libs else ir["module"]))
        if graphs[0] != graphs[1]:
            raise ValueError(f"{key} changed its graph")
        results[key] = dict(baseline=old, default=new)
    return results
