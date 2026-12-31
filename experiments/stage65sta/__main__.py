"""Build, verify and independently audit the retained two-clock project."""

import argparse
import json
from pathlib import Path

from ..stage57sta.reference import require
from .mapped import exercise
from .timing import HERE, build


def archive(args, name, value):
    (args.out/name).write_text(json.dumps(value, indent=2, sort_keys=True)+"\n")
    if args.compare:
        expected = json.loads((HERE/name).read_bytes())
        if name == "timing.json":
            expected["tools"]["xumi"]["sha256"] = value["tools"]["xumi"]["sha256"]
        require(expected == value, f"changed {name}")


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("compiler", "liberty", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    args.out.mkdir(parents=True)
    evidence, netlist, cells, links = build(args.compiler, args.liberty, args.out)
    archive(args, "timing.json", evidence)
    print(evidence["cost"])
    for key, scenario in evidence["cases"].items():
        print(key, scenario["status"], [(v["observed"], v["waived"], len(v["failed_max"]))
                                       for v in scenario["views"].values()])
    mapped = exercise(args.out, args.liberty, evidence, netlist, cells, links)
    archive(args, "mapped.json", mapped)


if __name__ == "__main__":
    main()
