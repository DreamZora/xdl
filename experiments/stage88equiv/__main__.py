"""Collect the existing hardware harness results and run independent mapping checks."""
import argparse
import gzip
import json
from pathlib import Path

from ..stage7d.measure import digest
from ..stage74.report import require
from . import OUTPUTS, SYSTEMS
from .mapping import inspect
from .probes import crossed
from .review import review


def collect(work):
    exports = work / "exports"
    result = dict(exports=json.loads((exports / "exports.json").read_bytes()), probes={}, mapping={},
                  hardware={k: json.loads((work / f"{k}.json").read_bytes()) for k in SYSTEMS},
                  faults=json.loads((work / "faults.json").read_bytes()))
    for name in SYSTEMS:
        roles = result["exports"]["cases"][name]
        base = exports / name / "rc2"
        require({k: digest(base / k) for k in OUTPUTS} == roles["rc2"]["files"], "changed baseline")
        project = exports / name / "trial"
        files = roles["trial"]["files"]
        result["mapping"][name] = inspect(project, name, files)
        if name != "r8":
            result["probes"][name] = crossed(project, name, files)
        print(name, result["mapping"][name]["locations"], flush=True)
    review(result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    result = collect(args.work)
    with args.out.open("xb") as stream:
        stream.write(gzip.compress(json.dumps(result, sort_keys=True).encode(), mtime=0))


if __name__ == "__main__":
    main()
