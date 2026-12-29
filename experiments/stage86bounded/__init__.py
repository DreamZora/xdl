"""Transactional, bounded reuse of immutable combinational dependency summaries."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
PATCH = HERE / "bounded.patch"
