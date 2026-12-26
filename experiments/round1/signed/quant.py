"""An optional policy on explicit, bounded inputs. No implicit state or resize."""
from dataclasses import dataclass

from . import ROOT, dimension
from ...baselines import fir


@dataclass(frozen=True)
class Quantizer:
    width: int
    discard: int
    output: int
    lower: int
    upper: int

    def __post_init__(self):
        dimension(self.width, 5, 64, "input")
        # The remainder and the high-bit group use slices of at least two bits.
        dimension(self.discard, 2, self.width - 3, "discard")
        dimension(self.output, 2, self.kept - 1, "output")
        edge = 1 << (self.width - 1)
        dimension(self.lower, -edge, edge - 1, "lower")
        dimension(self.upper, self.lower, edge - 1, "upper")
        # At the tie just above the largest (odd) quotient the carry
        # would wrap its sign before saturation. Require proven headroom.
        if self.upper >= edge - (1 << (self.discard - 1)):
            raise ValueError(f"rounded value may exceed signed[{self.kept}] at {self.upper}")

    @property
    def kept(self):
        return self.width - self.discard

    def nearest(self, source, target):
        d = self.discard
        half = 1 << (d-1)
        return [
            f"let whole = slice({source}, {self.width-1}, {d})",
            f"let rem = slice({source}, {d-1}, 0)",
            f"let up = (rem > {half}) | ((rem == {half}) & bit_at(whole, 0))",
            f"let {target} = up ? whole +% 1 : whole",
        ]

    def saturate(self, source, binding):
        top = self.kept - 1
        low = self.output - 1
        ones = (1 << (self.kept - low)) - 1
        sign = 1 << low
        # An untyped let cannot infer the nested pair of literals here.
        minimum = str(sign) if binding.startswith("drive ") else f"((slice({source}, {low}, 0) & 0) | {sign})"
        return [
            f"let high_bits = slice({source}, {top}, {low})",
            f"let fits = (high_bits == 0) | (high_bits == {ones})",
            f"{binding} = fits ? slice({source}, {low}, 0) : bit_at({source}, {top}) ? {minimum} : {sign-1}",
        ]


def fir_fragments():
    bounds = [(min(-128*w, 127*w), max(-128*w, 127*w)) for w in fir.COEFFICIENTS]
    lo, hi = map(sum, zip(*bounds))
    q = Quantizer(19, 7, 8, lo, hi)
    high, fits, drive = q.saturate("rounded", "drive data_out")
    yield "dsp/Fir5", 35, q.nearest("result", "rounded") + [high, fits]
    yield "dsp/Fir5", 50, [drive]


def fixed_variant(policy):
    q = Quantizer(17, 7, 8, -128*127 - 32768, 128*128 + 32767)
    source = (ROOT / "examples/dsp/FixedPipe.xdl").read_text().splitlines(keepends=True)
    if policy == "nearest":
        start, end = 29, 34
        replacement = q.nearest("wide", "nearest")
    elif policy == "saturate":
        start, end = 37, 40
        replacement = q.saturate("rounded", "let bounded")
    else:
        raise ValueError(f"unknown policy {policy!r}")
    old = source[start-1:end]
    if old[-1].split("=")[0].strip() != replacement[-1].split("=")[0].strip():
        raise ValueError(f"FixedPipe.xdl:{start}-{end}: stale binding")
    source[start-1:end] = ["        " + line + "\n" for line in replacement]
    return "".join(source)
