"""Generate controls by selecting the blocks of two existing FIRs."""
from pathlib import Path

from ..stage5.runner import edit
from ..syntax.verify_rtl import ROOT

HERE = Path(__file__).resolve().parent
OLD = (ROOT / "examples/dsp/Fir5.xdl").read_text()
NEW = (ROOT / "experiments/stage26dsp/fir/Fir5.xdl").read_text()
MUL = (ROOT / "examples/mac/Mul8.xdl").read_text()
WIRED = (HERE / "Mul8.xdl").read_text()
DOUBLE = WIRED[:WIRED.index("    let x1")] + MUL[MUL.index("    let x1"):]
LIB = ROOT / "stdlib"
CASES = ("old", "M", "ME", "MR", "MN", "MER", "MEN", "MRN", "MERN", "double", "wired")
FULL = ("old", "MERN", "wired")


def source(tag):
    if tag == "old":
        return OLD
    if tag in ("MERN", "double", "wired"):
        return NEW
    top = "import dsp.multiply as M\n"
    if tag != "M":
        top += "import std.numeric as Num\n"
    top += "\n" + OLD[:OLD.index("        // Each product")].replace("= Mul8(", "= M.Mul8(")
    extension = NEW if "E" in tag else OLD
    top += extension[extension.index("        // Each product"):extension.index("\n\n        //", extension.index("let total"))]
    if "R" in tag:
        top += "\n        inst rounder = Num.XRoundEven[W = 19, F = 7](data_in = result)\n"
        top += "        let rounded = rounder.rounded\n"
        w = 13
    else:
        top += "\n" + OLD[OLD.index("        let whole"):OLD.index("        let high_bits")]
        w = 12
    tail = OLD[OLD.index("        next d1"):]
    if "N" in tag:
        top += f"        inst clip = Num.XNarrow[W = {w}, N = 8](data_in = rounded)\n\n"
        tail = edit(tail, next(l for l in tail.splitlines() if "drive data_out" in l),
                    "        drive data_out = clip.saturated")
    else:
        top += f"        let high_bits = slice(rounded, {w-1}, 7)\n"
        top += f"        let fits = (high_bits == 0) | (high_bits == {(1 << (w-7))-1})\n\n"
        tail = tail.replace("bit_at(rounded, 11)", f"bit_at(rounded, {w-1})")
    return top + tail


def prepare(work, compiler, tag):
    (work / "Fir5.xdl").write_text(source(tag))
    (work / "Mul8.xdl").write_text({"wired": WIRED, "double": DOUBLE}.get(tag, MUL))
    command = [compiler, "Fir5.xdl"]
    if tag == "old":
        return [*command, "--lib", "Mul8.xdl"]
    (work / "multiply.xdl").write_text('library Multiply { export Mul8 from "Mul8.xdl" }\n')
    command += ["--library", "dsp.multiply=multiply.xdl"]
    if tag != "M":
        for sub, name in (("trial", "XExtend"), ("trial", "XNarrow"), ("std", "XRoundEven")):
            (work / f"{name}.xdl").write_bytes((LIB / sub / f"{name}.xdl").read_bytes())
        (work / "numeric.xdl").write_text((LIB / "std/numeric.xdl").read_text().replace("../trial/", ""))
        command += ["--library", "std.numeric=numeric.xdl"]
    return command
