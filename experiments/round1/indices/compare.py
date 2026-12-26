"""Recreate selected existing XDL blocks without parsing the baseline to derive coordinates."""
from pathlib import Path

from ...interrupts import controller
from ...irq_scale import generate
from ...rv32.parts import registers
from .layout import Index, View, pack

EXAMPLES = Path(__file__).resolve().parents[3] / "examples"


def locate(name, source, fragment):
    if source.count(fragment) != 1:
        raise ValueError(f"{name}: expected exactly one block starting {fragment.splitlines()[0]!r}")
    line = source[:source.index(fragment)].count("\n") + 1
    return [line, line + fragment.count("\n")]


def matrix():
    view = View("a_in", (4, 4), 8, "lsb")
    columns = []
    rows = []
    for col in range(4):
        lanes = [view.at(row, col) for row in range(4)]
        columns.append(f"col{col}")
        rows.append(f"let col{col} = cat({pack(lanes[2:])},\n                       {pack(lanes[:2])})")
    rows.append(f"let transposed = {pack(columns)}")
    yield "Input4", "\n        ".join(rows)
    view = View("b_buf", (4, 4), 8, "lsb")
    rows = []
    for row in range(4):
        terms = Index("load_index", 2).chain([view.at(row, i) for i in range(4)])
        rows.append(f"let w{row} = {' '.join(terms[:2])}\n                 {' '.join(terms[2:])}")
    yield "Controller4", "\n        ".join(rows)
    load = View("load_col_oh", (4,), 1, "lsb")
    yield "Array4", "\n        ".join(f"let load{i} = load_weight & {load.at(i)}" for i in range(4))


def compare():
    result = {}
    for mod, fragment in matrix():
        source = (EXAMPLES / "tiny_tpu" / f"{mod}.xdl").read_text()
        result[mod] = locate(mod, source, fragment)
    source = (EXAMPLES / "rv32/RegFile.xdl").read_text()
    if source != registers.source():
        raise ValueError("RegFile is out of sync with the existing generator")
    for port in (1, 2):
        leaves = ["0"] + [f"x{i}" for i in range(1, 32)]
        body = Index(f"rs{port}", 5).tree(f"q{port}", leaves)
        result[f"RegFile.q{port}"] = locate("RegFile", source, "\n        ".join(body))
    winner = View("winner", (32,), 1, "lsb")
    for count in range(1, 33):
        terms = [f"{winner.at(i)} ? {i+1} :" for i in range(count)]
        fragment = "let chosen = " + "\n                     ".join(terms + ["zeros"])
        locate(f"ApbIrq.{count}", controller.source(count), fragment)
    result["ApbIrq.configurations"] = 32
    events = View("events", (32,), 1, "lsb")
    for i in range(32):
        locate("IrqBank", generate.bank(),
               f"inst line{i} = IrqCell(clk = clk, rst = rst, pulse = {events.at(i)},")
    packed = pack([f"line{i}.pending" for i in range(32)])
    result["IrqBank"] = locate("IrqBank", generate.bank(), f"let marked = {packed}")
    for groups in (30, 31, 32):
        for key in ("pending", "enabled"):
            terms = Index("bank", 5).chain([f"group{i}.{key}" for i in range(groups)], default="0")
            # Match the printer's parentheses and indentation.
            formatted = ["(" + t.replace(" ? ", ") ? ") for t in terms[:-1]]
            fragment = f"drive {key} = " + "\n            ".join(formatted + [terms[-1]])
            result[f"IrqTree.{groups}.{key}"] = locate("IrqTree", generate.tree(groups), fragment)
    return result
