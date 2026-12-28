"""Bind a separate directory library without editing any installed source."""
from pathlib import Path

from ..stage78lang import require
from . import HERE

LIBRARY = HERE/"library"


def source(path, checked, coding="std.coding"):
    text = path.read_text()
    if checked or coding != "std.coding":
        require(not checked or coding == "std.coding", "incompatible wrapper variants")
        require(text.count("import std.coding as C") == 1, path)
        key = "checked.select" if checked else coding
        return text.replace("import std.coding as C", f"import {key} as C")
    return text


def roots(compiler, checked):
    return ["--library-root", compiler.parent/"stdlib"] + (["--library-root", checked] if checked else [])


def verify_units(units, child, case, compiler, checked, coding="std.coding", members=None):
    name = "XMux" if case.w else "XOneHotDecode"

    def verify(unit, prefix, path, params):
        require(unit["module"] == prefix+path.stem and unit["parameters"] == params and
                Path(unit["source"]).resolve() == path, (unit["module"], path, params))

    if checked:
        folder = checked/"checked"
        verify(child, "checked$select$$", folder/(name+".xdl"), case.params)
        subs = child["instances"]
        verify(units[subs["check"]["definition"]], "checked$select$$", folder/"IndexValid.xdl",
               dict(N=case.n))
        child = units[subs["pick"]["definition"]]
    prefix = coding.replace(".", "$")+"$$"
    folder = compiler.parent/"stdlib/std"
    verify(child, prefix, folder/(name+".xdl"), case.params)
    if members is not None:
        require(child["instances"].keys() == members.keys(), case.key)
        for instance, (module, params) in members.items():
            unit = units[child["instances"][instance]["definition"]]
            verify(unit, prefix, folder/(module+".xdl"), params)
