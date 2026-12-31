"""Probe public CLI selections, source locations and failed replacements."""
from hashlib import sha256
import json
from pathlib import Path
from shutil import copytree
import sys
import tomllib

from . import EXAMPLE, ICE, LOCAL, baseline, require, run, simulate
from .mapping import synth


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def bind(compiler, source, out, device, extensions, *, model=None, select=(), error=None, verify=True):
    args = [sys.executable, "-m", "xumi_tools", "bind", source, "--compiler", compiler,
            "--out", out, "--device", device]
    for package in extensions:
        args += ["--extension", package]
    if model:
        for key in ("reg", "gate"):
            args += ["--model", f"ice40.register.{key}={model}"]
    for name in select:
        args += ["--select", name]
    if verify:
        args += ["--verify"]
    diagnostic = run(*args, error=error)
    if error:
        require(not out.exists(), f"output remained after {error}")
        return diagnostic
    report = json.loads((out/"binding.json").read_text())
    require(report["sha256"] == {key: digest(out/key) for key in ("model.v", "bound.v")},
            "stale generated artifact")
    for package in extensions:
        name = tomllib.loads((package/"package.toml").read_text())["name"]
        files = report["lock"]["packages"][name]["files"]
        require("package.toml" in files and all(digest(package/path) == h for path, h in files.items()),
                f"{name}: stale package lock")
    return report


def origins(report, out, source, lanes, local, library, model, mapping, direct):
    top = source.stem
    package = tomllib.loads((library/"package.toml").read_text())
    manifest = package["bindings"]
    device = manifest["reg"]["device"]
    require(report["top"] == top and report["device"] == device and
            report["format"] == "xumi-physical-bind-v1", "wrong binding target")
    require(report["sources"] == mapping["sources"], "source lock differs from ordinary Xumi")
    rtl = (out/"bound.v").read_text().splitlines()
    defs, sites = report["definitions"], report["instances"]
    paths = {f"{top}.{lane}.stage": "reg" for lane in lanes}
    paths[f"{top}.choose"] = "gate"
    require(sites.keys() == paths.keys() and len(defs) == 2, "incomplete or unexpected replacements")
    summary = {}
    for path, key in paths.items():
        site = sites[path]
        spec = manifest[key]
        target = package["name"]+"."+key
        ref = mapping["paths"][path]
        leaf = defs[ref]
        require(site["definition"] == ref and site["binding"] == leaf["binding"] == target and
                site["physical"] == path+".physical", f"{path}: lost instance identity")
        require(all(leaf[field] == spec[field] for field in
                    ("logical", "parameters", "cell", "input_pins", "output_pins", "behavior"))
                and leaf.get("cell_parameters", {}) == spec.get("cell_parameters", {}), path)
        origin = local/"Lane.xum" if key == "reg" else source
        parent, name = path.rsplit(".", 1)
        entry = mapping["definitions"][mapping["paths"][parent]]["instances"][name]
        require(Path(site["source"]).resolve() == origin and site["call"] == entry["source"]
                and site["connections"] == entry["pins"], f"{path}: stale source or pin mapping")
        clocks = [item for item in mapping["timing"]["clock_bindings"] if item["instance"] == path]
        require(clocks == ([site["clock"]] if key == "reg" else []) and
                (site["clock"] is not None) == (key == "reg"), f"{path}: clock mismatch")
        line = site["rtl_line"]
        require(line > 0 and "physical" in rtl[line-1], f"{path}: invalid RTL line {line}")
        selected_model = model or library/package["files"][spec["model"]]
        require(leaf["model"]["sha256"] == digest(selected_model) and
                Path(leaf["model"]["path"]).resolve() == selected_model, f"{path}: stale model")
        verification = leaf["verification"]
        expected = 0 if direct else (16 if key == "reg" else 4)
        require(verification["status"] == ("not_run" if direct else "passed") and
                verification["cases"] == expected, f"{path}: {verification}")
        summary[path] = dict(binding=target, call=site["call"], source=origin.name,
                             physical=site["physical"], cases=expected, cell=leaf["cell"])
    return summary


def design(work, compiler, model, *, renamed=False):
    work.mkdir()
    source = EXAMPLE/"Bank.xum"
    lanes = ("left", "right")
    if renamed:
        content = source.read_text().replace("module Bank(", "module Rewired(")
        source = work/"Rewired.xum"
        lanes = ("first", "second")
        source.write_text(content.replace("left", lanes[0]).replace("right", lanes[1]))
    result = baseline(work, compiler, source, LOCAL)
    mapping = json.loads(run(compiler, source, "--library", f"local.cells.logic={LOCAL/'Logic.xum'}",
                             "--emit", "map"))
    for device, lib, prefix in (("lab", LOCAL, "local.cells"), ("ice40", ICE, "ice40.register")):
        physical = model if device == "ice40" else None
        if device == "ice40" and not physical:
            continue
        packages = [LOCAL, ICE] if physical else [LOCAL]
        models = [physical] if physical else [LOCAL/"LabReg.v", LOCAL/"LabGate.v"]
        auto, manual = work/device, work/(device+"-manual")
        report = bind(compiler, source, auto, device, packages, model=physical)
        selected = bind(compiler, source, manual, device, [ICE, LOCAL], model=physical,
                        select=[prefix+".reg", prefix+".gate"])
        sites = origins(report, auto, source, lanes, LOCAL, lib, physical, mapping, False)
        require(origins(selected, manual, source, lanes, LOCAL, lib, physical, mapping, False) == sites
                and digest(auto/"bound.v") == digest(manual/"bound.v"), "explicit binding differs")
        require(digest(auto/"model.v") == digest(work/"ordinary.v"), "logical RTL modified")
        result[device] = dict(sites=sites, bound=simulate(auto, source.stem, "bound.v", *models))
        if physical:
            result[device].update(synth(auto, source.stem, lanes, physical))
    if model and not renamed:
        faulty = copytree(ICE, work/"direct package")
        edit(faulty/"package.toml", "enable | rst", "enable")
        out = work/"direct"
        report = bind(compiler, source, out, "ice40", [LOCAL, faulty], model=model, verify=False)
        result["direct"] = dict(sites=origins(report, out, source, lanes, LOCAL, faulty, model, mapping, True),
                                bound=simulate(out, source.stem, "bound.v", model, direct=True),
                                **synth(out, source.stem, lanes, model, direct=True))
        error = bind(compiler, source, work/"invalid", "ice40", [LOCAL, faulty], model=model, error="E_SIM")
        require(all(part in error for part in ("ice40.register.reg", "Bank.left.stage", "Bank.right.stage",
                                                "SampleReg.xum", "case=", "expected=0 actual=1")), error)
        result["direct"]["verification_error"] = "E_SIM"
    return result


def edit(path, old, new):
    original = path.read_text()
    require(original.count(old) == 1, f"{path}: edit no longer targets one occurrence of {old}")
    path.write_text(original.replace(old, new))


def same_name(work, compiler):
    """A second SampleReg negates data internally. Only the logical member matches."""
    other = work/"other package"
    other.mkdir(parents=True)
    (other/"package.toml").write_text("""schema = 1
name = "other.cells"
version = "1.0.0"
[files]
index = "Logic.xum"
sample = "SampleReg.xum"
[libraries]
logic = "index"
""")
    index = other/"Logic.xum"
    index.write_text('library Logic { export SampleReg from "SampleReg.xum" }\n')
    register = (LOCAL/"SampleReg.xum").read_text()
    (other/"SampleReg.xum").write_text(register.replace("enable ? data", "enable ? !data"))

    source = work/"Contrast.xum"
    top = (EXAMPLE/"Bank.xum").read_text().replace("module Bank(", "module Contrast(")
    source.write_text("import other.cells.logic as Other\n" + top.replace(
        "drive q_l =", "inst guard = Other.SampleReg(clk = clk, rst = rst, enable = en_r, data = !d_r)\n"
        "        drive q_l =").replace("drive q_r = right.q", "drive q_r = guard.q"))
    command = (compiler, source, "--library", f"local.cells.logic={LOCAL/'Logic.xum'}",
               "--library", f"other.cells.logic={index}")
    mapping = json.loads(run(*command, "--emit", "map"))
    out = work/"bound"
    report = bind(compiler, source, out, "lab", [other, LOCAL])
    origins(report, out, source, ("left", "right"), LOCAL, LOCAL, None, mapping, False)
    ident = mapping["paths"]["Contrast.guard"]
    require(ident != mapping["paths"]["Contrast.right.stage"] and ident not in report["definitions"],
            "same-name collision")
    module = mapping["definitions"][ident]["v"]["name"]
    original = (out/"model.v").read_text()
    start = original.index(f"module {module}(")
    body = original[start:original.index("endmodule", start)+len("endmodule")]
    require(body in (out/"bound.v").read_text(), "unbound same-name module was modified")
    return dict(untouched=ident, selected=mapping["paths"]["Contrast.right.stage"],
                original=simulate(out, "Contrast", "model.v"),
                bound=simulate(out, "Contrast", "bound.v", LOCAL/"LabReg.v", LOCAL/"LabGate.v"))
