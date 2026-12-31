"""Independent checks of ordinary Xumi trial library components."""

from pathlib import Path

from ..narrow_fix import library as narrow_library

MASK_BEFORE = Path(__file__).resolve().parents[1] / "stage78mask/before/XMaskMerge.xum"


def library(path, historical=False):
    """Original trial, RC1 with the narrow fix, or current library."""
    if historical and path.stem == MASK_BEFORE.stem:
        return MASK_BEFORE
    return narrow_library(path, historical is True)
