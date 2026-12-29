"""Independently replay all exports and physical coordinates on the 88e binary."""
import argparse
import json
from pathlib import Path

from ..stage7d.measure import digest
from ..stage74.report import require
from ..stage88equiv.mapping import inspect
from ..stage88equivd.edges import check
from ..stage88equivd.emit import generate
from ..stage88verify import PROGRAMS


def collect(work, programs):
    require({k: digest(p) for k, p in programs.items()} == PROGRAMS, "wrong 88e builds")
    data = dict(programs=PROGRAMS, edges={k: check(v) for k, v in programs.items()},
                exports=generate(work / "exports", programs), mapping={})
    for name, pair in data["exports"].items():
        target = work / "exports" / name / "B"
        data["mapping"][name] = inspect(target, name, pair["B"]["files"])
        print(name, data["mapping"][name]["locations"], flush=True)
    require({k: digest(p) for k, p in programs.items()} == PROGRAMS, "program changed")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("A", "B", "work"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    data = collect(args.work, dict(A=args.A.resolve(strict=True), B=args.B.resolve(strict=True)))
    with (args.work / "exports.json").open("x") as out:
        json.dump(data, out, sort_keys=True, indent=2)
