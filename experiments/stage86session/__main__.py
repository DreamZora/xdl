"""Measure the same two windows as the original bounded-cache trial."""
from ..stage86reuse.__main__ import main
from . import CHANGES, PATCH

if __name__ == "__main__":
    main(PATCH, changes=CHANGES)
