"""ECP5 replay of the common 39b synchronous read socket."""

from pathlib import Path

from ..stage39b.shared import DEPTHS, VARIANTS

HERE = Path(__file__).resolve().parent
SIZES = tuple(sorted((*DEPTHS, 16, 32), reverse=True))
CASES = [(d, v) for d in SIZES for v in VARIANTS]
