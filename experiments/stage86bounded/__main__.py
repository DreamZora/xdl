"""Replay the same 86c paired edits, with just the candidate changed."""
from ..stage86reuse.__main__ import main
from . import PATCH

if __name__ == "__main__":
    main(PATCH)
