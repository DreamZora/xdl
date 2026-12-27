"""Independent contracts for two operating modes and a neutral control."""
from itertools import product
from pathlib import Path

from ...stage10 import CHECKS, PAIRS
from ...sta_probe.ihp.check import CASES

HERE = Path(__file__).resolve().parent
CORNERS = tuple(c for c, *_ in CASES)
FAST, TYP, SLOW = CORNERS
MODES = ("speed", "peripheral")
VIEWS = tuple(product(MODES, CORNERS))
CONTROL = "control"
# Period in ns and minimum output budget in fs. Independent of the SDC.
LIMITS = {CONTROL: (10, -50_000), "speed": (1, -50_000), "peripheral": (10, -200_000)}
GRID = frozenset((m, c, *key) for m, c in VIEWS for key in CHECKS)
DROPPED = ("total[4]", "sum[4]", "min")


def require(value, reason):
    if not value:
        raise ValueError(reason)


def inventory(entries):
    """Preserve duplicates until cardinality and full key identity are verified."""
    seen = {}
    for key, point in entries:
        require(key not in seen, f"duplicate: {key}")
        require(key in GRID, f"wrong mode, corner or endpoints: {key}")
        seen[key] = point
    missing = sorted(GRID - seen.keys())
    if missing:
        raise ValueError(f"missing {len(missing)}, first {missing[0]}")
    return seen


def envelope(grid):
    """Keep ties. Never combine arrival from one view with required from another."""
    checked = inventory(grid.items())
    winners = {}
    for key in CHECKS:
        candidates = {view: checked[(*view, *key)].slack for view in VIEWS}
        slack = min(candidates.values())
        winners[key] = (slack, [v for v in VIEWS if candidates[v] == slack])
    return winners
