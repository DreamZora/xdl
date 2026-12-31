"""F40 on a two-stage arithmetic pipeline with a reset forwarded by its parent."""
from pathlib import Path

from ..example_history import ROOT as HISTORY
from ..mac.oracle import SOURCES

HERE = Path(__file__).resolve().parent
MAC_SOURCES = tuple(HISTORY / "examples/mac" / src.name for src in SOURCES)


def input_name(path):
    """Keep the recorded repository path for frozen designs and local constraints."""
    root = HISTORY if path.is_relative_to(HISTORY) else HERE.parents[1]
    return str(path.relative_to(root))
