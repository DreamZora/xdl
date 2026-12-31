"""Check byte coverage independently of the derived constants used in XUMI."""

from pathlib import Path

from experiments.constant_math.hold.fixtures import EDIT, fragment

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[2] / "constant_math/hold/answers/direct/1/fragment.xum"
CASES = [*EDIT, *(fragment(32, n) for n in (20, 32, 33))]
