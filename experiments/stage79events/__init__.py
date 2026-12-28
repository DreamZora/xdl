"""Stage 79 R8 and editor trial with paired, fixed release inputs."""
import gzip
import json
from pathlib import Path

from ..stage74.report import require

HERE = Path(__file__).resolve().parent


def archived():
    return json.loads(gzip.decompress((HERE.parent/"stage74/rc/runs.json.gz").read_bytes()))


def read(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def write(path, data):
    with path.open("xb") as out:
        out.write(gzip.compress(json.dumps(data, separators=(",", ":"), sort_keys=True).encode(), mtime=0))
