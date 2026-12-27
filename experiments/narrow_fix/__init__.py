"""Select the one frozen library file when verifying the original 13/17 archives."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
BEFORE = HERE / "before" / "XNarrow.xdl"
CURRENT = HERE.parents[1] / "stdlib/trial/XNarrow.xdl"


def library(path, historical=False):
    return BEFORE if historical and path == CURRENT else path
