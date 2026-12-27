"""Compare the complete 51 replay with 50c and only store permitted differences."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from ..rtl_map.audit import require
from . import HERE, SEAL, case, sealed
from .oracle import WIDTHS, FAULTS

ARCHIVE = HERE / "gates.json"


def checksum(report):
    return sha256((json.dumps(report, indent=2, sort_keys=True) + "\n").encode()).hexdigest()


def expand(previous, edits):
    current = deepcopy(previous)
    current["builds"] = edits["builds"]
    for key, row in edits["native"].items():
        item = current["cases"][key]
        item["netmap"] = row["netmap"]
        item["outputs"]["gates"] = row["gates"]
    return current


def inspect(previous, current):
    sealed()
    require(previous["seal"] == current["seal"] == SEAL, "changed task")
    require(set(current["builds"]) == {"interpreter", "orc"}, "missing compiler")
    keys = {f"{case(a,b).key}/{mode}/{variant}" for a, b in WIDTHS
            for mode in ("ordinary", "native") for variant in ("clean", *FAULTS)}
    require(set(previous["cases"]) == set(current["cases"]) == keys, "incomplete case coverage")
    replacements = {}
    for key, item in current["cases"].items():
        if "/native/" not in key:
            continue
        before = previous["cases"][key]["outputs"]["gates"]
        after = item["outputs"]["gates"]
        for field in ("products", "flops", "raw_state"):
            require(before[field] == after[field], f"{key} changed {field}")
        require((item["netmap"] == previous["cases"][key]["netmap"]) ==
                (after["sha256"] == before["sha256"]), f"{key} source map changed inconsistently")
        replacements[key] = dict(netmap=item["netmap"], gates=after)
    patch = dict(previous=checksum(previous), current=checksum(current),
                 builds=current["builds"], native=replacements)
    # This catches changes to the old spelling, stimuli, faults, all simulator
    # output, diagnostics, interface sources, tools and the other three outputs.
    require(checksum(expand(previous, patch)) == checksum(current), "unexpected change outside gates")
    return patch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    previous = json.loads((HERE / "results.json").read_bytes())
    report = json.loads(args.report.read_bytes())
    patch = inspect(previous, report)
    if not args.compare:
        print(json.dumps(patch, indent=2, sort_keys=True))
        return
    saved = json.loads(ARCHIVE.read_bytes())
    frozen = expand(previous, saved)
    require(saved == inspect(previous, frozen), "incorrect original archive")
    frozen["builds"] = report["builds"]
    require(checksum(frozen) == checksum(report), "different outputs or costs")
    print(f"Matched {len(report['cases'])} complete replays. Same builds:",
          saved["builds"] == report["builds"])


if __name__ == "__main__":
    main()
