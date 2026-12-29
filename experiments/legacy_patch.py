"""Keep the 1.0.1 library and its --std catalog together during historical replays."""
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
import subprocess
import tarfile
from tempfile import TemporaryDirectory

REVISION = "1957cad31394064f90c2968fe8abe0d636b05ca2d76ca396f3c9989ef9bdbd69"


@contextmanager
def release_tree(*, catalog=False):
    inputs = ["stdlib", "xdl_tools"] if catalog else ["stdlib"]
    data = subprocess.check_output(["git", "archive", REVISION, "--", *inputs],
                                   cwd=Path(__file__).resolve().parents[1])
    with TemporaryDirectory(prefix="xdl-1.0.1-") as tmp:
        with tarfile.open(fileobj=BytesIO(data)) as tree:
            tree.extractall(tmp, filter="data")
        yield Path(tmp).resolve()
