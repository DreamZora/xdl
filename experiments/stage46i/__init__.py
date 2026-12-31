"""Paired applications of the two masked RAM policies and a split decoder."""
from dataclasses import dataclass
from pathlib import Path

from ..legacy_release import ROOT as V1
from ..syntax.verify_rtl import ROOT

HERE = Path(__file__).resolve().parent
# The archived instance graph and mutations require the original std.memory callers.
EXAMPLES = V1 / "examples/stage46i"
LIB = Path("stdlib/std")
FILES = [LIB/(n+".xdl") for n in ("memory", "XBankSplit", "XMaskedReadOld", "XMaskedReadNew")]
BIND = ["--library", "std.memory=stdlib/std/memory.xdl"]


@dataclass(frozen=True)
class Case:
    top: str
    width: int
    low: int
    high: int
    mode: str
    pin: str

    @property
    def name(self):
        return self.top

    @property
    def depth(self):
        return self.low+self.high

    @property
    def full(self):
        return (1 << self.width)-1

    @property
    def ports(self):
        inputs = dict(rst=1, advance=1, column=3, replace=1, pixel=8, mask=8)
        if self.mode == "read_new":
            inputs = dict(rst=1, lookup=1, destination=3, patch=1, slot=3, path=12, mask=12)
        return inputs, {"hit": 1, self.pin: self.width}

    @property
    def member(self):
        return "XMaskedReadNew" if self.mode == "read_new" else "XMaskedReadOld"


LINE = Case("LineTap", 8, 5, 2, "read_old", "previous")
ROUTE = Case("RouteLookup", 12, 1, 4, "read_new", "route")
CASES = (LINE, ROUTE)
