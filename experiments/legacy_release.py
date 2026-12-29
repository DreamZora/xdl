"""Read pre-split experiment inputs at their original paths, outside the live library.

This is exclusively a fixture for tests of historical results. No compiler,
installed command, project resolver or public catalog consults this directory.
"""
from io import BytesIO
from pathlib import Path
import subprocess
import tarfile
from tempfile import TemporaryDirectory


REVISION = "3739ef936c1ba04fcf9b44056349732a91a2c67d9c84f86a8c0b7ff134420cdf"


def extract_inputs(destination):
    data = subprocess.check_output(
        ["git", "archive", REVISION, "stdlib", "examples", "xdl_tools/catalog/std.toml"],
        cwd=Path(__file__).resolve().parents[1],
    )
    with tarfile.open(fileobj=BytesIO(data)) as tree:
        tree.extractall(destination, filter="data")


_snapshot = TemporaryDirectory(prefix="xdl-1.0.0-inputs-")
ROOT = Path(_snapshot.name).resolve()
extract_inputs(ROOT)


def source(path):
    """Resolve a historical input while leaving experiment scripts in this checkout."""
    path = Path(path)
    base = ROOT if path.parts[:1] in (("stdlib",), ("examples",)) else Path(__file__).resolve().parents[1]
    return base / path
