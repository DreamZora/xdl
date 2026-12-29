"""Bounded replay and dependency reuse, without any output-format changes."""
from pathlib import Path

from ..stage86reuse import CHANGES as GRAPH

HERE = Path(__file__).resolve().parent
PATCH = HERE / "session.patch"
CHANGES = (*GRAPH, "src/vectors.rs")
