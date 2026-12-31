"""Measure the same two windows as the original bounded-cache trial."""
import os

from xumi_tools.coverage import require
from ..stage86reuse.__main__ import main
from . import CHANGES, PATCH


def preflight():
    require(0 <= os.getloadavg()[0] < 12, "load precondition failed")


if __name__ == "__main__":
    main(PATCH, changes=CHANGES, preflight=preflight)
