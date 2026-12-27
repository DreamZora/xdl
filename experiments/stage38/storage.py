"""Isolate the generic-cell cost of the optional lowering on the complete 8b corpus."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from . import HERE


def compare(base, trial):
    a, b = json.loads(base), json.loads(trial)
    before, after = a.pop("designs"), b.pop("designs")
    binaries = [r.pop("compiler") for r in (a, b)]
    if (a != b or binaries[0] == binaries[1] or a["quick"] or a["samples"] != 12621
            or a["faults"] != 8 or a["targets"] != ["sv", "v", "rtlil", "gates"]
            or before.keys() != after.keys() or len(before) != 74):
        raise ValueError("incomplete or mixed storage runs")
    changed = {f"read_new_W{w}_D{d}" for w in (1, 8, 17) for d in (1, 3, 5, 8, 9)} | {"collision"}
    costs = {}
    for name, old in before.items():
        new = after[name]
        if name not in changed:
            if old != new:
                raise ValueError(f"{name}: unrelated change")
            continue
        width = int(old["config"].split("_W")[1].split("_")[0])
        left, right = old["hardware"], new["hardware"]
        for fmt in ("sv", "v"):
            source, target = left.pop(fmt), right.pop(fmt)
            values = {k: target["mapped"][k]-v for k, v in source["mapped"].items()}
            if values != dict(cells=2*width+1, flops=2*width+1) or source["sha256"] == target["sha256"]:
                raise ValueError(f"{name}: unexpected cost in {fmt}")
            costs.setdefault(name, {})[fmt] = [source["mapped"], target["mapped"]]
        if old != new:
            raise ValueError(f"{name}: changed inputs, netlist or fault")
    if costs.keys() != changed:
        raise ValueError("missing read_new case")
    return dict(**a, compilers=binaries, reports=[sha256(x).hexdigest() for x in (base, trial)], costs=costs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("trial", type=Path)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    result = compare(args.baseline.read_bytes(), args.trial.read_bytes())
    if args.compare:
        ref = json.loads((HERE/"storage.json").read_bytes())
        if dict(result, compilers=ref["compilers"], reports=ref["reports"]) != ref:
            raise ValueError("different costs, tools or vector set")
        print("compiler builds", result["compilers"])
    else:
        print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
