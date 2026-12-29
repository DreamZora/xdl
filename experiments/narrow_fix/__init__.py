"""Select the one frozen library file when verifying the original 13/17 archives."""
from pathlib import Path

from ..legacy_release import ROOT as V1

HERE = Path(__file__).resolve().parent
BEFORE = HERE / "before" / "XNarrow.xdl"
CURRENT = V1 / "stdlib/trial/XNarrow.xdl"


def library(path, historical=False):
    return BEFORE if historical and path == CURRENT else path
