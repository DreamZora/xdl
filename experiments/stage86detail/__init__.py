"""RC2 hot-session breakdown, retaining the stage 86b order and clocks."""
from pathlib import Path

from ..stage86phases import PHASES as ORIGINAL

HERE = Path(__file__).resolve().parent
EXTRA = ("propagate", "top_finish", "top_scan", "cached_cones", "new_cones", "top_graph",
         "top_cycle", "retire", "drop_def", "drop_plan", "drop_cones",
         "limits", "layouts", "inline", "schedule")
PHASES = ORIGINAL + EXTRA
GROUPS = {
    "connections": ("top_scan", "cached_cones", "new_cones", "top_graph", "top_cycle"),
    "release": ("retire", "drop_def", "drop_plan"),
    "expansion": ("limits", "layouts", "inline", "schedule"),
}
