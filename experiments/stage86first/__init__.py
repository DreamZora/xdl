"""Bounded replay and dependency reuse, without any output-format changes."""
from pathlib import Path

from ..stage86reuse import CHANGES as GRAPH

HERE = Path(__file__).resolve().parent
PATCH = HERE / "first.patch"
CHANGES = (*GRAPH, "src/vectors.rs")
