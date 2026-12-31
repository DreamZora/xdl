"""Frozen per-pixel oracle and an explicit Xumi implementation of the same wiring."""
from hashlib import sha256
import json
from pathlib import Path

from ..stage5.runner import edit
from ..stage13.cases import Case
from ..stage39b.shared import require
from .oracle import GROUPS, FAULTS, rows

HERE = Path(__file__).resolve().parent
FILE = "Strip.xum"
SEAL = "602dfaf519832ca37ba3b390b24c58e184630dbe7eae5a1a1dfda2b2ad23e957"
MUTATIONS = {
    "left": ("shl(dots, offset)", "shr(dots, offset)"),
    "blank": ("shr(dots, offset)", "sar(dots, offset)"),
    "extend": ("sar(dots, offset)", "shr(dots, offset)"),
    "phase": ("repeat(phase, G)", "repeat(cat(slice(phase, 1, 0), bit_at(phase, 2)), G)"),
    "polarity": ("repeat(polarity, W)", "dots & 0"),
    "stall": ("(room & offer)", "offer"),
}


def checksum(data):
    return sha256(data).hexdigest()


def sealed():
    content = "".join(f"{checksum((HERE / path).read_bytes())}  {path}\n"
                      for path in ("contract.md", "oracle.py"))
    require(content.encode() == (HERE / "SHA256SUMS").read_bytes() and
            checksum(content.encode()) == SEAL, "contract or input changed")
    first = json.loads((HERE / "first.json").read_text())
    require(first["source"] == checksum((HERE / "first" / FILE).read_bytes()), "changed first draft")
    return first


def concat(value, count):
    if count == 1:
        return value
    half = count // 2
    return f"cat({concat(value, half)}, {concat(value, count-half)})"


def explicit(source, groups):
    """Expand a separate, fixed-width circuit with a guard against accidental reuse."""
    width = 3 * groups
    lines = ["let blank = dots & 0", "let edge = bit_at(dots, W - 1)",
             "let border = " + concat("edge", width)]
    for prefix, output in (("l", "moving_left"), ("r", "padded"), ("s", "stretched")):
        prior = "dots"
        fill = "border" if prefix == "s" else "blank"
        for i in range(width.bit_length() + 1):
            n = 2**i
            if n >= width:
                moved = fill
            elif prefix == "l":
                moved = f"cat(slice({prior}, W - {n+1}, 0), slice(blank, {n-1}, 0))"
            else:
                moved = f"cat(slice({fill}, {n-1}, 0), slice({prior}, W - 1, {n}))"
            name = output if n >= width else f"{prefix}{n}"
            lines.append(f"let {name} = bit_at(offset, {i}) ? {moved} : {prior}")
            prior = name
    lines.append("let select_mask = " + concat("phase", groups))
    lines.append("let invert_mask = " + concat("polarity", width))
    start = source.index("let moving_left")
    stop = source.index("let aligned")
    text = source[:start] + "".join(line + "\n        " for line in lines) + source[stop:]
    return edit(text, ") {\n    const W", f") where G == {groups} {{\n    const W")


def source(groups, mode):
    text = (HERE / FILE).read_text()
    if mode == "explicit":
        return explicit(text, groups)
    if mode == "candidate":
        return text
    if mode == "count":
        require(text.count("(dots, offset)") == 3, "expected three shifts")
        return text.replace("(dots, offset)", "(dots, slice(offset, bits(W) - 1, 0))")
    return edit(text, *MUTATIONS[mode])


def case(groups):
    width = groups * 3
    return Case("Strip", dict(G=groups),
                dict(clk=1, rst=1, cancel=1, offer=1, take=1, dots=width,
                     offset=width.bit_length()+1, right=1, extend=1, phase=3, polarity=1),
                dict(available=1, present=1, pins=width),
                [(r["inputs"], r["expect"], r["before"]) for r in rows(groups)], width+1)


def events(design):
    return [dict(inputs=dict(pins, clk=c), expect=view) for pins, after, before in design.vectors
            for c, view in enumerate((before, after))]


def fault_at(design, mode):
    if mode not in FAULTS:
        return None
    width = design.outputs["pins"]
    i = FAULTS[mode]
    actual = dict(left=0, blank=3 * 2**(width-2), extend=0,
                  phase=6 * ((2**width-1)//7), polarity=0, stall=0, count=1)[mode]
    return i, "after", "pins", design.vectors[i-1][1]["pins"], actual
