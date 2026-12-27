"""Fixed 65-bit Probe, two rising edges after acceptance, one request each cycle."""
from pathlib import Path

from ..stage35b import source as pipeline

HERE = Path(__file__).resolve().parent
WIDTH = 65
RADIX = "8x9"
DELAY = 2


def source():
    return pipeline(WIDTH, RADIX, True)
