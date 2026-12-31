"""Predeclared path segments, independent of STA reports and synthesis names."""
from pathlib import Path
import shutil

from ...example_history import ROOT as HISTORY
from ...stage8b.system import prepare

HERE = Path(__file__).resolve().parent
TOPS = ("Pe", "TileQueue", "NativeMcu")
BUSES = {"a_in": ("input", 32), "b_in": ("input", 32),
         "a_tile": ("output", 128), "b_tile": ("output", 128)}


def project(work, unit):
    if unit == "NativeMcu":
        return prepare(work, "r6a2", "irq").args
    filenames = {"Pe": ["tiny_tpu/Pe.xdl", "mac/Mul8.xdl"],
                 "TileQueue": ["conv/TileQueue.xdl"]}[unit]
    for filename in filenames:
        shutil.copyfile(HISTORY/"examples"/filename, work/Path(filename).name)
    return [unit+".xdl"] + (["--lib", "Mul8.xdl"] if unit == "Pe" else [])


def paths(unit):
    if unit == "Pe":
        for launch in (0, 7):
            for capture in (15, 31):
                yield f"weight[{launch}]", f"result[{capture}]"
    elif unit == "TileQueue":
        for bank in range(4):
            for slot in range(2):
                for bit in (0, 31):
                    a = f"act{bank}[{slot}][{bit}]"
                    b = f"wt{bank}[{slot}][{bit}]"
                    yield f"a_in[{bit}]", a
                    yield a, f"a_tile[{32*(bit//8)+8*bank+bit%8}]"
                    yield f"b_in[{bit}]", b
                    yield b, f"b_tile[{32*bank+bit}]"
    elif unit == "NativeMcu":
        core = "board.soc.core"
        fabric = "board.soc.fabric"
        for bit in (0, 31):
            def pin(net):
                return f"{net}[{bit}]"
            for start, end in ((core+".cpu.rhs", core+".bridge.payload"),
                               (core+".bridge.payload", fabric+".box0.write_data"),
                               (fabric+".box0.write_data", fabric+".word"),
                               ("scratch.value", fabric+".value"),
                               (fabric+".value", core+".cpu.result")):
                yield pin(start), pin(end)
            for slot in (0, 255):
                word = pin(f"scratch.cells[{slot}]")
                yield pin(fabric+".word"), word
                yield word, pin("scratch.value")
    else:
        raise ValueError(unit)
