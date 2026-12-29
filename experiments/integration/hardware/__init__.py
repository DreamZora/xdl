"""Verify the development binary against real hardware outputs and RC2."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULT = HERE / "results.json.gz"
