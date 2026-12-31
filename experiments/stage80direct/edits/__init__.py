"""Fresh paired edits against the direct std.coding trial."""
from pathlib import Path

from ...stage80fourth import Edit

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[1]) / "edits"
ORDER = (("Select", "library"), ("Select", "explicit"),
         ("Decode", "explicit"), ("Decode", "library"))
STAGES = dict(start=(Edit(6, 3), Edit(7)), first=(Edit(3, 7), Edit(6)))
