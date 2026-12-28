"""Untimed Capture edit sequences for memory diagnosis."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
BLOCK = 101
ROUNDS = dict(plain=4040, objects=4040, trace=808, flat=4040)
