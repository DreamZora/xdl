"""Third-round held-out timing migration."""
from pathlib import Path

DESIGN = Path("experiments/stage63hold")
PROJECT = [DESIGN/"FaultLog.xum", "--lib", DESIGN/"Indicator.xum", "--timing", DESIGN/"board.xumt"]
