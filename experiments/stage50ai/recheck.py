"""Re-evaluate the original submissions after changing only structural multiplier logic."""
import argparse
import json
from pathlib import Path

from ..stage33b.__main__ import digest
from ..stage39c import require
from . import HERE, WIDTHS
from .__main__ import key, libraries
from .control import collect
from .grade import digest as text_digest

NATIVE = ("a-native", "b-native")


def check_mapping(old, new):
    require(old.keys() == new.keys(), "missing mapping fields")
    unchanged = {"ff", "mul", "trace"}
    require(all(old[k] == new[k] for k in unchanged), "changed state, multiplication or trace")
    require(new["combinational"] >= 0 and new["bytes"] > 0, "invalid sizes")


def gate(data, task, name):
    return data["answers"][task]["first"]["cases"][name]["hardware"]["gates"]


def compare_answers(run):
    original = json.loads((HERE/"results.json").read_bytes())
    require(libraries() == original["library"], "standard library changed")
    original["compilers"]["candidate"] = run["compilers"]["candidate"]
    for task in NATIVE:
        for width in WIDTHS:
            old = gate(original, task, key(width))
            new = gate(run, task, key(width))
            check_mapping(old, new)
            old.update(new)
    require(original == run, "changed observations, faults, tools, other backends or baseline")


def compare_topology(data, controls):
    original = json.loads((HERE/"control.json").read_bytes())
    report = {}
    for task in NATIVE:
        report[task] = {}
        for width in WIDTHS:
            name = key(width)
            old = original[task][name]["gates"]
            new = controls[task][name]["gates"]
            require(old.keys() == new.keys(), "incomplete control pair")
            first = gate(data, task, name)
            require(old["first"].keys() == new["first"].keys(), "incomplete first topology")
            if "control" in new:
                check_mapping(old["control"], new["control"])
            for variant, row in new.items():
                cells = row["cells"]
                ff = sum(n for k, n in cells.items() if "DFF" in k)
                costs = first if variant == "first" else row
                require(ff == costs["ff"] and sum(cells.values())-ff == costs["combinational"],
                        "mapped cell count mismatch")
                require(row["depth"] > 0 and all(n > 0 for n in cells.values()), "invalid topology")
            report[task][name] = dict(hardware=first, topology=new)
            old.update(new)
    require(original == controls, "changed library or non-gate topology")
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=Path)
    p.add_argument("--candidate", type=Path, required=True)
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("--compare", action="store_true")
    args = p.parse_args()
    work = args.run.resolve()
    binary = args.candidate.resolve(strict=True)
    data = json.loads((work/"results.json").read_bytes())
    compare_answers(data)
    require(digest(binary) == data["compilers"]["candidate"], "wrong compiler for this replay")
    controls = collect(work, binary, args.jobs, data)
    report = dict(candidate=digest(binary), mappings=compare_topology(data, controls),
                  originals={f: digest(HERE/f) for f in ("results.json", "control.json")},
                  results=digest(work/"results.json"), control=digest(work/"control.json"))
    require(report["candidate"] == data["compilers"]["candidate"], "compiler changed")
    (work/"recheck.json").write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    if args.compare:
        prior = json.loads((HERE/"recheck.json").read_bytes())
        # The candidate hash appears in results.json. Normalize only that field.
        data["compilers"]["candidate"] = prior["candidate"]
        checksum = text_digest(json.dumps(data, sort_keys=True, indent=2)+"\n")
        print("different builds", report["candidate"] != prior["candidate"])
        require(prior == dict(report, results=checksum, candidate=prior["candidate"]),
                "different delivered artifacts or control topology")
    print("144 hardware replays, only 18 native gate mappings allowed to change")


if __name__ == "__main__":
    main()
