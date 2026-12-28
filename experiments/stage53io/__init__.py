"""Check the actual CLI against the stage52cold physical netlists and traces."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
COLD = HERE.parent/"stage52cold"/"results.json"
LEGACY = "systemverilog-2012"
NATIVE = "verilog-2005"
