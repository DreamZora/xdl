"""Finite static topology with an explicitly paid runtime selector."""
from dataclasses import dataclass
from pathlib import Path

from ...example_history import ROOT as FROZEN_ROOT
from ...round1.indices.layout import Index, pack
from ...syntax.verify_rtl import ROOT

RAM = FROZEN_ROOT / "examples/storage/ram.xdl"
MANUAL = Path(__file__).with_name("manual.xdl")
LEAF = "Ram$W$8$D$3"
COUNTS = (1, 3, 4)
MODES = ("fixed", "chain", "tree")


@dataclass(frozen=True)
class Group:
    n: int
    mode: str
    top = "Banks"

    def __post_init__(self):
        if type(self.n) is not int or not 1 <= self.n <= 8 or self.mode not in MODES:
            raise ValueError("expected a static bank count 1..8 and a known selector")

    @property
    def topology(self):
        return {self.top: {f"b{i}": LEAF for i in range(self.n)}, LEAF: {}}

    @property
    def ports(self):
        size = self.n.bit_length()  # Reserve at least one invalid bank code.
        return (dict(rst=1, re=1, ra=2, we=1, wa=2, wdata=8, mask=8, rb=size, wb=size),
                dict(tap=8, lanes=8*self.n))

    @property
    def name(self):
        return f"{self.mode}{self.n}"

    def source(self):
        bits = self.n.bit_length()
        lines = [f"""module Banks(
    in clk: clock, in rst: bit, in re: bit, in ra: uint[2],
    in we: bit, in wa: uint[2], in wdata: uint[8], in mask: uint[8],
    in rb: uint[{bits}], in wb: uint[{bits}],
    out tap: uint[8], out lanes: uint[{8*self.n}]
) {{
    sync rising(clk) reset high(rst) {{"""]
        labels = []
        for i in range(self.n):
            labels.append(f"b{i}.q")
            lines.append(f"        inst b{i} = Ram[W = 8, D = 3](clk = clk, rst = rst, re = re, raddr = ra,")
            lines.append(f"            we = we & (wb == {i}), waddr = wa, wdata = wdata, mask = mask)")
        index = Index("rb", bits)
        if self.mode == "fixed":
            tap = labels[0]
        elif self.mode == "chain":
            tap = " ".join(index.chain(labels, default="0"))
        else:
            # Typed padding for subtrees containing no live bank.
            leaves = labels + ["(b0.q & 0)"] * ((1 << bits) - self.n)
            lines.extend("        " + line for line in index.tree("level", leaves))
            tap = f"level_0_{(1 << bits)-1}"
        lines += [f"        drive tap = {tap}", f"        drive lanes = {pack(labels)}", "    }", "}"]
        return "\n".join(lines) + "\n"
