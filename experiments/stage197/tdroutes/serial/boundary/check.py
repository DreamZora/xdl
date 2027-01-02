"""Measure boundary projections on archived non-target layouts."""
from collections import defaultdict, Counter
import json
from pathlib import Path
import re
import sys

from frames import check
from longline import read, save, lookup, level, locations
from tiles import split, tile
from trees import edges


def requests():
    ledger = read("/ledger.json")
    check(ledger["target"]=="yadan_monitor/timing-23" and len(ledger["rows"])==460,"target")
    wanted = {}
    for row in ledger["rows"]:
        for step in row["steps"]:
            if step["owner"]!="boundary":
                continue
            name = step["dst"]
            item = step["src"],step["alias"]
            check(wanted.setdefault(name,item)==item,"ambiguous destination")
    check(len(wanted)==5, "scope")
    return wanted


def cases(group="all"):
    names = read("/labels.json")
    check(names==read("/archive.json") and len(names)==len(set(names))==233, "labels")
    for i,name in enumerate(names):
        if name=="yadan_monitor/timing-23":
            continue
        if (group=="learn" and i>=161) or (group=="review" and i<161):
            continue
        data = None
        if group!="all":
            data = Path("/samples",str(i)).read_bytes()
            check(len(data)==1259*488,"payload")
        yield i,name,edges(Path("/history",str(i)).read_text()),data


def relative(a,b):
    x,y,dst = split(b)
    u,v,src = split(a)
    return x,y,dst,(u-x,v-y,src)


def inventory(report):
    wanted = requests()
    profiles,locate = lookup()
    details = {node:dict(active=[],same=[],other=[],interior=[],supports=[],offsets=[]) for node in wanted}
    grid = {}
    for node,(src,alias) in wanted.items():
        x,y,dst,key = relative(alias,node)
        grid[dst] = node,key
        rows = profiles.get(dst,{})
        if rows:
            details[node].update(offsets=sorted(next(iter(rows.values()))), supports=list(rows))
    e7 = read("/e7.json")
    check(len(e7["files"])==108 and "yadan_monitor/timing-23" not in e7["files"],"training overlap")
    details["x35y21_e7"].update(offsets=e7["offsets"],supports=[s for s,code in e7["codes"]])
    boundary = defaultdict(list)
    store = {node:0 for node in wanted}
    streams = defaultdict(int)
    xy = {}
    for i,name,graph,raw in cases():
        seen = {}
        for a,b in graph:
            a,b = a.replace(".","_",1),b.replace(".","_",1)
            streams[a,b] |= 1<<i
            x,y,dst,key = relative(a,b)
            if dst in grid:
                node,target = grid[dst]
                if b==node:
                    details[node]["active"].append([i,key])
                    if key==target:
                        details[node]["same"].append(i)
                        store[node] |= 1<<i
                if x==40:
                    details[node]["other"].append([i,y,key])
                elif tile(x,y):
                    details[node]["interior"].append([i,x,y,key])
            if x==40 and re.fullmatch("[nsew][126]beg[0-9]+",dst):
                boundary[dst].append([y,i,key])
    for node,record in details.items():
        x,y,dst,key = relative(wanted[node][1],node)
        record["joint"] = [list(pair) for pair,word in streams.items() if word==store[node]]
        report[node] = dict(uses=len(record["active"]), selected=len(record["same"]),
                            right=len(record["other"]), common=len(record["joint"]),
                            same_inner=sum(k==key for _,_,_,k in record["interior"]),
                            field=len(record["offsets"]), known=key in record["supports"])
    save("details",details)
    save("right",boundary)


if __name__=="__main__":
    report = {}
    try:
        if sys.argv[1] in ("detours","pin"):
            from detours import write
            write(report,sys.argv[1]=="pin")
        elif sys.argv[1] in ("right","all"):
            from links import join
            join(report,sys.argv[1])
        elif sys.argv[1]=="inventory":
            inventory(report)
        else:
            from evaluate import study
            study(sys.argv[1],report)
    finally:
        print(json.dumps(report,indent=2))
