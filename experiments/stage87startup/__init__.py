"""Measure cold source delivery with and without the tail of process startup."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROUNDS = 510
CPUS = (10, 12)
MODES = ("direct", "ready")
