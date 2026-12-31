"""Check discrete signed-narrowing contracts without changing the library."""
from pathlib import Path

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[0])
ROOT = HERE.parents[1]
DEV = "f80900b27a85405414ee22946a18decbda7a644a520cfee40e2d9e0486516096"
WIDTHS = ((9, 8), (13, 8), (26, 8))
