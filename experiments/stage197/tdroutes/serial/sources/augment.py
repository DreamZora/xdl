"""Join measured off-design words onto the physical graph by predecessor, not by bit."""
from collections import Counter
import json
from pathlib import Path
import tomllib

from frames import check
import gaps
import learn
from opens import PROBES,positions,read
from project import graph,key,predecessor
from readback import reject


def join(step, row, used, anchors, incoming, fields, known):
    dst,src = step["dst"],step["src"]
    owner,spelling = key(dst,step["alias"])
    choices = fields[owner]
    check(row["from"]==src==predecessor(dst,spelling) and incoming.count(src)==1, "wrong driver")
    anchor = anchors[dst.partition("_")[0]]
    prior = {w["bit"]:int(w["value"]) for w in row["writes"]}
    check(set(prior)=={anchor+p for p in choices["prior"]},"old footprint")
    codes = {tuple(k):v for k,v in choices["rows"]}
    offsets = choices["offsets"]
    check(known[owner].keys()<=codes.keys(),"omitted prior candidate")
    for k,observed in known[owner].items():
        check(all(codes[k][offsets.index(d)]==v for d,v in observed.items()), "prior choice drift")
    selected = codes[spelling]
    peers = {k for k,v in codes.items() if v==selected}
    check({predecessor(dst,k) for k in peers}=={src}, "ambiguous predecessor")
    check(all(codes[k]==selected for k in codes if predecessor(dst,k)==src),"inconsistent spelling")
    locations = [anchor+d for d in offsets]
    values = dict(zip(locations,selected,strict=True))
    check(prior.items()<=values.items(),"changed old bit")
    extra = values.keys()-prior.keys()
    check(extra and extra.isdisjoint(used), "address conflict")
    check(all(values[p]==1 for p in extra), "not verified by open pair")
    options = [v for k,v in codes.items() if k not in peers]+[selected]
    check(options.count(selected)==1,"duplicate driver")
    return dict(src=src,positions=locations,writes=list(values.items()),codes=options),extra


def main(report):
    grid = positions()
    prior = tomllib.loads(Path("/device.toml").read_text())
    old = {s["to"]:s for s in prior["switches"]}
    used = {w["bit"] for item in prior["sites"]+prior["switches"] for w in item.get("writes",[])}
    check(len(used)==12707, "baseline footprint")
    fields = read("/choices.json")
    links = {}
    steps = {}
    for row in read("/ledger.json")["rows"]:
        for s in row["steps"]:
            if key(s["dst"],s["alias"]) in PROBES:
                check(steps.setdefault(s["dst"],s)==s, "repeated destination")
    check(len(steps)==len(PROBES)==7, "ambiguous scope")
    known,_ = gaps.install()
    learn.extend(known)
    incoming = graph(steps)
    controls = report["faults"] = Counter()
    stats = report["stats"] = Counter()
    changes = {}
    for dst,step in sorted(steps.items()):
        row = old[dst]
        args = grid,incoming[dst],fields,known
        link,extra = join(step,row,used,*args)
        controls[reject("address conflict",join,step,row,used|extra,*args)]+=1
        changed = [dict(w) for w in row["writes"]]
        changed[0]["value"] = not changed[0]["value"]
        controls[reject("changed old bit",join,step,dict(row,writes=changed),used,*args)]+=1
        controls[reject("wrong driver",join,step,dict(row,**{"from":dst}),used,*args)]+=1
        check(join(step,row,used,*args)==(link,extra), "restore")
        links[dst]=link
        used.update(extra)
        changes[dst]=dict(old=[w["bit"] for w in row["writes"]],added=sorted(extra))
        stats["prior"]+=len(row["writes"])
        stats["added"]+=len(extra)
        stats["destinations"]+=1
    check(len(used)==12707+stats["added"], "graph footprint")
    with Path("/out/upgrade.json").open("x") as f:
        json.dump(dict(upgrades=links),f)
    with Path("/out/increment.json").open("x") as f:
        json.dump(changes,f)


if __name__=="__main__":
    report = {}
    try:
        main(report)
    finally:
        print(json.dumps(report,indent=2))
