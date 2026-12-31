"""F40 on a two-stage arithmetic pipeline with a reset forwarded by its parent."""
from pathlib import Path

from ..mac.oracle import SOURCES as MAC_SOURCES

HERE = Path(__file__).resolve().parent


def input_name(path):
    return str(path.relative_to(HERE.parents[1]))
