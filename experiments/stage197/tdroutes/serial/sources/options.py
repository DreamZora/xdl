"""Inspect every outstanding physical target before looking at newly generated images."""
from collections import Counter
from pathlib import Path
import json

from frames import check
from inspect_routes import key
from tiles import split


def cases():
    ledger = json.loads(Path("/ledger.json").read_bytes())
    check(ledger["target"]=="yadan_monitor/timing-23" and len(ledger["rows"])==460, "target ledger")
    assignments = {}
    for row in ledger["rows"]:
        for step in row["steps"]:
            if step["owner"] == "ordinary":
                check(assignments.setdefault(step["dst"],step)==step, "assignment")
    check(len(assignments)==53, "ordinary scope")
    return assignments


def rows():
    target = cases()
    history = json.loads(Path("/index.json").read_bytes())
    banned = set(target)
    missing = {}
    for dst, item in sorted(target.items()):
        name, code = key(item["alias"],dst)
        position = split(item["src"])
        x,y,_ = split(dst)
        strand = (position[0]-x,position[1]-y,position[2])
        entry = missing.setdefault((name,code,strand),dict(name=name,key=code,path=strand,targets=[],sites={}))
        entry["targets"].append(dst)
    for (name,code,_),entry in missing.items():
        for src, i, net, dst, values in history["rows"][name]:
            if dst not in banned and tuple(src) == code:
                entry["sites"].setdefault(dst,[]).append([i,net,values])
    return list(missing.values())


if __name__ == "__main__":
    result = rows()
    summary = Counter(len(entry["sites"]) for entry in result)
    with Path("/out/needs.json").open("x") as fp:
        json.dump(result, fp)
    print(json.dumps(dict(kinds=len(result), layout_support=summary),indent=2))
