"""Bind a separate directory library without editing any installed source."""
from pathlib import Path

from ..stage78lang import require
from . import HERE

LIBRARY = HERE/"library"


def source(path, checked):
    text = path.read_text()
    if checked:
        require(text.count("import std.coding as C") == 1, path)
        return text.replace("import std.coding as C", "import checked.select as C")
    return text


def roots(compiler, checked):
    return ["--library-root", compiler.parent/"stdlib"] + (["--library-root", LIBRARY] if checked else [])


def verify_units(units, child, case, compiler, checked):
    name = "XMux" if case.w else "XOneHotDecode"

    def verify(unit, prefix, path, params):
        require(unit["module"] == prefix+path.stem and unit["parameters"] == params and
                Path(unit["source"]).resolve() == path, (unit["module"], path, params))

    if checked:
        folder = LIBRARY/"checked"
        verify(child, "checked$select$$", folder/(name+".xdl"), case.params)
        subs = child["instances"]
        verify(units[subs["check"]["definition"]], "checked$select$$", folder/"IndexValid.xdl",
               dict(N=case.n))
        child = units[subs["pick"]["definition"]]
    verify(child, "std$coding$$", compiler.parent/"stdlib/std"/(name+".xdl"), case.params)
