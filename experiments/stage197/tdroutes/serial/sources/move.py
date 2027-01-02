"""Find non-target single-net detours using only the observed directed graph."""
from collections import Counter
from pathlib import Path
import json
import re
import sys

from detours import emit, path
from frames import check
from inspect_routes import nets
from options import rows
from tiles import split


def grid():
    result = {}
    with Path("/full.dmp").open() as source:
        for line in source:
            root, _, tail = line.partition(":")
            if not root.startswith("x"):
                continue
            x,y,label = split(root)
            if not 17 <= x <= 39 or not 14 <= y <= 38 or x % 8 == 0:
                continue
            if not re.fullmatch(r"[qf]\d|fx\d|[nesw][12]beg\d|local\d|clk0",label):
                continue
            result[root] = [node for node,n in Counter(tail.split()).items()
                            if n == 1 and split(node)[0] % 8 and 17 <= split(node)[0] <= 39
                            and 14 <= split(node)[1] <= 38]
    return result


def shifted(wire, delta):
    x,y,_ = split(wire)
    dx,dy,label = delta
    return f"x{x+dx}y{y+dy}_{label}"


def available(text, graph):
    network = dict(nets(text))
    observed = {dst for branches in network.values() for _,dst in branches}
    block = {name.partition("\n")[0].strip() for name in text.split("\n\tnet ")[1:] if "feedthroughs" in name}
    for net, branches in network.items():
        if net in block or not 3 <= len(branches) <= 16:
            continue
        start, root = branches[0]
        if root not in graph or not re.fullmatch(r"x\d+y\d+_slice\[\d\]\.(?:q|fx?)\[\d\]", start):
            continue
        ends = [(a,b) for a,b in branches if "slice[" in b or "pad[" in b]
        if not 1 <= len(ends) <= 3 or any(not re.fullmatch(
                r"x\d+y\d+_slice\[\d\]\.(?:[abcde]|mi)\[\d\]",b) for _,b in ends):
            continue
        # Retain every off-net conductor. Each new branch gets disjoint interiors.
        used = observed - {b for _,b in branches[1:]}
        yield net,branches,ends,used


def candidates(entry, graph, branches, ends, used, blocked):
    root = branches[0][1]
    x,y,_ = split(root)
    name = entry["name"]
    for endpoint in ends:
        goal = endpoint[0]
        if "beg" not in name and split(goal)[2] != name:
            continue
        points = ([goal] if "beg" not in name else
                  [f"x{a}y{b}_{name}" for a,b in [(x,y),(x+1,y),(x-1,y),(x,y+1),(x,y-1),(x+2,y),(x-2,y)]])
        for pivot in points:
            if pivot in blocked or pivot in used:
                continue
            source = shifted(pivot,entry["path"])
            if pivot not in graph.get(source, ()) or source in used or source in {a for a,b in ends}:
                continue
            # A normal short segment has one or two exits. The edit uses
            # the same local name as the target, including midpoint labels.
            avoid = used | {a for a,b in ends}
            prefix = path(graph,root,{source},avoid | {pivot},5)
            if not prefix:
                continue
            middle = [(shifted(pivot,entry["key"]),pivot)]
            avoid = avoid | {b for _,b in prefix+middle}
            suffix = [] if pivot == goal else path(graph,pivot,{goal},avoid,5)
            if suffix is None:
                continue
            trial = [branches[0], *prefix, *middle, *suffix, endpoint]
            for extra in ends:
                if extra == endpoint:
                    continue
                branch = path(graph,root,{extra[0]},avoid | {b for _,b in trial},5)
                if not branch:
                    break
                trial.extend([*branch,extra])
            else:
                occupied = {b for _,b in trial}
                check(len(occupied)==len(trial) and not (occupied-{root}) & used, "route conflict")
                check(sorted(ends)==sorted((a,b) for a,b in trial if "slice[" in b),"terminal mismatch")
                if trial != branches:
                    return pivot,trial


def write(planned,missing):
    restore = {}
    for i,case in enumerate(sorted({v["case"] for v in planned.values()})):
        label = f"restore{i:02}"
        with Path("/out",label+".pnl").open("x") as f:
            f.write(Path("/history",case).read_text())
        with Path("/out",label+".adc").open("x") as f:
            f.write(Path("/pins").read_text())
        restore[case] = label
    with Path("/out/plans.json").open("x") as f:
        json.dump(dict(edited=planned,restore=restore),f)
    print(json.dumps(dict(edited=len(planned),restored=len(restore),missing=missing),indent=2))


def pairs():
    history = json.loads(Path("/index.json").read_bytes())
    graph = grid()
    request = [dict(name="a0",key=(0,0,"n2end6"),path=(0,-2,"n2beg6")),
               dict(name="a0",key=(0,0,"e2mid7"),path=(-1,0,"e2beg7"))]
    avoid = {s["dst"] for row in json.loads(Path("/ledger.json").read_bytes())["rows"]
             for s in row["steps"] if s["dst"].endswith("_a0")}
    avoid.update(dst for src,_,_,dst,_ in history["rows"]["a0"]
                 if tuple(src) in {entry["key"] for entry in request})
    planned = {}
    for case in history["cases"]:
        if not case.startswith("yadan_monitor/"):
            continue
        text = Path("/history",case).read_text()
        for net,branches,ends,used in available(text,graph):
            if sum(a.endswith("_a0") for a,b in ends)!=1:
                continue
            pair = [candidates(entry,graph,branches,ends,used,avoid) for entry in request]
            if None in pair or pair[0][0]!=pair[1][0]:
                continue
            for i,(pivot,trial) in enumerate(pair):
                tag = f"alt{len(planned)}"
                emit(text,Path("/pins").read_text(),net,trial,tag)
                planned[tag] = dict(case=case,net=net,pivot=pivot,index=i)
                avoid.add(pivot)
            break
        if len(planned)==6:
            break
    check(len(planned)==6,"paired cases")
    write(planned,{})


def collect():
    history = json.loads(Path("/index.json").read_bytes())
    request = rows()
    graph = grid()
    avoid = {wire for item in request for wire in item["targets"]}
    planned = {}
    for j,item in enumerate(request):
        item["needs"] = max(0,3-len(item["sites"]))
        item["blocked"] = set(item["sites"]) | avoid
        item["tested"] = set()
    for case in history["cases"]:
        if not case.startswith("yadan_monitor/"):
            continue
        text = Path("/history",case).read_text()
        adc = Path("/pins").read_text()
        check("LOCATION=P34" in adc and "LOCATION=P52" in adc, "ADC")
        nets_available = list(available(text, graph))
        for j,item in enumerate(request):
            if not item["needs"] or case in item["tested"]:
                continue
            for net,branches,ends,used in nets_available:
                option = candidates(item,graph,branches,ends,used,item["blocked"])
                if option is None:
                    continue
                pivot,trial = option
                tag = f"c{j:02}-{item['needs']}"
                emit(text,adc,net,trial,tag)
                planned[tag] = dict(case=case, net=net, pivot=pivot, index=j)
                item["needs"] -= 1
                item["blocked"].add(pivot)
                item["tested"].add(case)
                break
        if all(not t["needs"] for t in request):
            break
    write(planned,{j:t["needs"] for j,t in enumerate(request) if t["needs"]})


if __name__ == "__main__":
    if sys.argv[1:]==["pairs"]:
        pairs()
    else:
        collect()
