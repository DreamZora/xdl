"""Third-round held-out timing migration."""
from pathlib import Path

DESIGN = Path("experiments/stage63hold")
PROJECT = [DESIGN/"FaultLog.xdl", "--lib", DESIGN/"Indicator.xdl", "--timing", DESIGN/"board.xdlt"]
