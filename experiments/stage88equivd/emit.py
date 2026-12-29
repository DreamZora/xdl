"""Run generation, independent source checks and crossed-probe replays."""
import argparse
import json
from pathlib import Path

from ..stage7d.measure import digest
from ..stage74.report import require
from ..stage88equiv import SYSTEMS
from ..stage88equiv.emit import export
from ..stage88equiv.mapping import inspect
from ..stage88equiv.probes import crossed
from .edges import check
from .review import valid_programs


def generate(folder, programs):
    folder.mkdir()
    cases = {}
    for name in SYSTEMS:
        root = folder / name
        root.mkdir()
        pair = {role: export(root / role, exe, name) for role, exe in programs.items()}
        a, b = root / "A", root / "B"
        require(pair["A"] == pair["B"], f"{name} artifacts or receipts")
        names = {p.name for p in a.iterdir()}
        require(names == {p.name for p in b.iterdir()}, f"{name} files")
        for key in names:
            require((a / key).read_bytes() == (b / key).read_bytes(), f"{name}/{key}")
        cases[name] = pair
        print(name, "identical exports", flush=True)
    return cases


def collect(work, programs):
    ids = {k: digest(v) for k, v in programs.items()}
    valid_programs(ids)
    data = dict(programs=ids, edges={k: check(v) for k, v in programs.items()},
                exports=generate(work / "exports", programs), probes={}, mapping={})
    for name, pair in data["exports"].items():
        actual = work / "exports" / name / "B"
        files = pair["B"]["files"]
        data["mapping"][name] = inspect(actual, name, files)
        if name != "r8":
            data["probes"][name] = crossed(actual, name, files)
        print(name, data["mapping"][name]["locations"], flush=True)
    require({k: digest(v) for k, v in programs.items()} == ids, "program changed")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("A", "B", "work"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    data = collect(args.work, dict(A=args.A.resolve(strict=True), B=args.B.resolve(strict=True)))
    with (args.work / "exports.json").open("x") as out:
        json.dump(data, out, sort_keys=True, indent=2)
