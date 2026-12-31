"""Stage 83: measure installed packages and isolated kernel probes separately."""
from pathlib import Path

from ..evidence import read_json

HERE = Path(__file__).resolve().parent
ARCHIVE = "2ea491a81654865881104689430375cb4598f58e0dd5008cf128a6eb2f0d04a3"


def historical(path):
    """Read controls from the tree that published the two RC windows."""
    return read_json(ARCHIVE, Path("experiments") / path)
