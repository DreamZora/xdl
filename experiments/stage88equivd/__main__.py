"""Combine the candidate hardware runs and the independent export checks."""
import argparse
import gzip
import json
from pathlib import Path

from ..stage88equiv import SYSTEMS
from .review import records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    data = json.loads((args.work / "exports.json").read_bytes())
    data["hardware"] = {k: json.loads((args.work / f"{k}.json").read_bytes()) for k in SYSTEMS}
    data["faults"] = json.loads((args.work / "faults.json").read_bytes())
    records(data)
    with args.out.open("xb") as out:
        out.write(gzip.compress(json.dumps(data, sort_keys=True).encode(), mtime=0))
