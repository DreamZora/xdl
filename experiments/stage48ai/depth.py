"""Supplementary topology check using all mapped netlists of a completed replay."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
from shutil import which

from ..stage33b.__main__ import digest, run
from ..stage39c import require
from ..stage45ai.hardware import FORMATS
from . import HERE, TASKS, WIDTHS
from .oracle import design


def inspect(path, top, width, evidence):
    require(digest(path/"mapped.v") == evidence["mapped"], "wrong mapped netlist")
    require(digest(path/"source") == evidence["source"], "wrong source")
    module = json.loads((path/"cells.json").read_bytes())["modules"][top]
    cells = Counter(c["type"] for c in module["cells"].values() if c["type"] != "$scopeinfo")
    ff = sum(n for k, n in cells.items() if "DFF" in k)
    require(ff == evidence["ff"] and sum(cells.values())-ff == evidence["combinational"], cells)
    if top == "Record":
        label = module["ports"]["packet"]["bits"][width:]
        require(len(set(label)) == 3 and label == label[:3]*3, "header nets not shared")
    report = run(path, "yosys", "-Q", "-T", "-p", "read_json cells.json; ltp -noff")
    scores = re.findall(rf"Longest topological path in {top} \(length=(\d+)\)", report)
    require(len(scores) == 1 and "Warning:" not in report, report)
    return dict(depth=int(scores[0]), cells=cells)


def collect(root):
    evidence = json.loads((HERE/"results.json").read_bytes())
    actual = json.loads((root/"results.json").read_bytes())
    print("different builds", evidence.pop("compilers") != actual.pop("compilers"))
    require(evidence == actual, "wrong run")
    require(evidence["tools"]["yosys"] == digest(Path(which("yosys"))), "wrong Yosys")
    data = {}
    for task in TASKS:
        cases = evidence["answers"][task]["first"]["cases"]
        data[task] = {}
        for width in WIDTHS:
            hw = cases[str(width)]["hardware"]
            top = design(task[0], width).top
            data[task][str(width)] = {
                fmt: inspect(root/(task+"-first")/f"{width}-{fmt}", top, width, hw[fmt])
                for fmt in FORMATS
            }
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    report = collect(args.root)
    (args.root/"depth.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    if args.compare:
        require(report == json.loads((HERE/"depth.json").read_bytes()), "topology changed")
    print("128 mapped circuits, depth and cells per format")
