"""Pre-refresh inputs for archived comparisons, never a user project search path."""
from io import BytesIO
from pathlib import Path
import subprocess
import tarfile
from tempfile import TemporaryDirectory

REVISION = "612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89"
_tree = TemporaryDirectory(prefix="xdl-alpha1-examples-")
ROOT = Path(_tree.name).resolve()


def _extract():
    data = subprocess.check_output(
        ["git", "archive", REVISION, "--", "examples", "stdlib",
         "experiments/stdlib", "experiments/sta_probe/demo.tcl"],
        cwd=Path(__file__).resolve().parents[1],
    )
    with tarfile.open(fileobj=BytesIO(data)) as tree:
        tree.extractall(ROOT, filter="data")


_extract()
