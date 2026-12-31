"""Validate package binding and all four target texts against the actual flat exports."""
from hashlib import sha256
import json
import re

from ..r8.hardware.runner import FILES
from ..stage7d.measure import digest
from ..syntax.verify_rtl import run, ToolFailure
from .project import PACKAGES, OWNER, TOP


def unqualify(text):
    for key in PACKAGES:
        text = text.replace(key.replace(".", "$")+"$$", "")
    return text


def canonical(text):
    # Preserve all operations, ports, wire names, cell types, widths and constants.
    # Only the package prefixes and source spans change in this experiment.
    text = re.sub(r'(?m)^  attribute \\src "[^"\n]+"$', "", unqualify(text))
    return re.sub(r"(?m) +// xumi:[^\n]+$", "", text)


def emitted(design, compiler, folder):
    folder.mkdir(parents=True)
    design.xumi(compiler, "--emit", "netmap", "-o", folder/"map.json")
    mapping = json.loads((folder/"map.json").read_bytes())
    if mapping["top"] != TOP or mapping["images"] != {
        k: digest(design.work/(k.lower()+".hex")) for k in ("CODE", "DATA")
    }:
        raise ValueError("missing top or image")
    for src, expected in mapping["sources"].items():
        if digest(design.work/src) != expected:
            raise ValueError(f"changed source {src}")
    for target, name in FILES.items():
        design.xumi(compiler, "--emit", target, "-o", folder/name)
        if digest(folder/name) != mapping["outputs"][target]["sha256"]:
            raise ValueError(f"netmap disagrees with {target}")
    return mapping


def binding(design, compiler, mapping):
    graph = json.loads(run(design.work, compiler, *design.args[:-4], "--emit", "sources"))
    if {src["path"]: src["sha256"] for src in graph["files"]} != mapping["sources"]:
        raise ValueError("source list and netmap disagree")
    keys = set()
    for row in graph["bindings"]:
        key = row["key"]
        keys.add(key)
        if (row["library"], row["local"]) != PACKAGES[key][:2]:
            raise ValueError(f"wrong import {key}")
    for src in graph["files"]:
        if src["kind"] == "module" and src["name"] != TOP:
            name = src["name"]
            key = OWNER[name]
            if (src["key"], src["public"]) != (key, name in PACKAGES[key][2]):
                raise ValueError(f"wrong owner or visibility of {name}")
    declared = {arg.split("=")[0] for arg in design.args[2:-4:2]}
    if declared != keys or len(keys) != len(graph["bindings"]):
        raise ValueError("missing or duplicate binding")
    return sorted(keys)


def missing(design, compiler):
    index = next(i for i, arg in enumerate(design.args) if arg.startswith("soc.cpu.ops="))
    args = design.args[:index-1]+design.args[index+1:-4]
    try:
        run(design.work, compiler, *args, "--emit", "sources")
    except ToolFailure as error:
        msg = str(error).splitlines()[1]
        if error.code != 1 or "PipeCore32.xum:" not in msg or "E_IMPORT" not in msg or "soc.cpu.ops" not in msg:
            raise
        return msg
    raise ValueError("unbound CPU arithmetic package accepted")


def compare(folder, a, b, old, new):
    before = emitted(a, old, folder/"flat")
    after = emitted(b, new, folder/"library")
    keys = binding(b, new, after)
    expected = {}
    for path, name in before["paths"].items():
        if name == TOP:
            expected[path] = TOP
        else:
            expected[path] = OWNER[name.split("$")[0]].replace(".", "$")+"$$"+name
    if after["paths"] != expected or set(after["definitions"]) != set(expected.values()):
        raise ValueError("different hardware hierarchy")

    def timing(unit):
        return {name: (d["clock"], d["edge"], d["reset"]) for name, d in unit.get("domains", {}).items()}

    domains = 0
    for name, info in after["definitions"].items():
        base = before["definitions"][unqualify(name)]
        if info["parameters"] != base["parameters"] or timing(info) != timing(base):
            raise ValueError(f"{name}: different parameters or clocks")
        domains += len(timing(info))
    outputs = {}
    for target, name in FILES.items():
        left, right = folder/"flat"/name, folder/"library"/name
        stripped = canonical(left.read_text())
        if stripped != canonical(right.read_text()):
            raise ValueError(f"changed {target} beyond package names and source locations")
        outputs[target] = dict(flat=digest(left), library=digest(right),
                               normalized=sha256(stripped.encode()).hexdigest())
    return dict(keys=keys, definitions=len(after["definitions"]), instances=len(expected)-1,
                domains=domains, sources=after["sources"], images=after["images"], outputs=outputs)
