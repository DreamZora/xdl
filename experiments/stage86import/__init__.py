"""Prune summaries at the first graph. Keep temporary data within the project session."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
PATCH = HERE/"import.patch"
