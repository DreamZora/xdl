"""Preserve independent three-valued references and minimal Xumi replay prefixes."""

from pathlib import Path

from experiments.stage92.mask import expected, words
from experiments.stage92.maskedit import trace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
ARCHIVE = ROOT / "docs/measurements/stage-98/properties/unknown/results.json"
STDLIB = ROOT / "stdlib"


def vectors(top):
    if top == "PatchRegister":
        return list(trace(8))
    return [(dict(zip(("prior", "replacement", "mask"), pins, strict=True)), expected(*pins))
            for pins in words(8)]
