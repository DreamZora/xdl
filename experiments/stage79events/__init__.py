"""Stage 79 R8 and editor trial with paired, fixed release inputs."""
import gzip
import json
from pathlib import Path

from ..evidence import read_json
from ..stage74.report import require

HERE = Path(__file__).resolve().parent
REVISION = "d41774d3f917bd5546418f46b1e75ad4699a548ee8f03fa1ab35f869685da744"


def archived():
    return read_json(REVISION, "experiments/stage74/rc/runs.json.gz")


def read(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def write(path, data):
    with path.open("xb") as out:
        out.write(gzip.compress(json.dumps(data, separators=(",", ":"), sort_keys=True).encode(), mtime=0))
