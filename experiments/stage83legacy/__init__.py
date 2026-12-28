"""Stage 83: retain the RC1 library and the complete 14-way comparison."""
import gzip
import json
from pathlib import Path

from ..stage6a.oracle import _unique_object

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
RC1 = ROOT / "stage77/rc1/unified.json"


def read(path):
    data = path.read_bytes()
    return json.loads(gzip.decompress(data) if path.suffix == ".gz" else data, object_pairs_hook=_unique_object)
