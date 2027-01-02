"""Join non-target observations only when the observed code and graph agree."""
from collections import Counter, defaultdict
from pathlib import Path

from edge_check import cases, requests, relative
from evaluate import RIGHT, INNER, WIDTH
from frames import check, parse
from longline import level, locations, lookup, read, save
from readback import reject


def incident(wanted):
    incoming = defaultdict(list)
    with Path("/full.dmp").open() as f:
        for line in f:
            src,sep,row = line.partition(":")
            if not sep or not src.startswith(("x3","x4")):
                continue
            for dst in row.split():
                if dst in wanted:
                    incoming[dst].append(src)
    return incoming


def require_arc(row,source):
    check(row.count(source)==1,"unknown physical choice")


def check_idle(model,bases,report):
    scope = {dst:offsets for dst,offsets in model.items() if dst in RIGHT}
    stats = report["idle"] = Counter()
    for i,name,graph,raw in cases("review"):
        active = set()
        for a,b in graph:
            if b.split(".",1)[-1] in scope:
                active.add(b)
        for (x,y),base in bases.items():
            for dst,offsets in scope.items():
                if f"x{x}y{y}.{dst}" in active:
                    continue
                stats[dst]+=1
                check(not any(level(raw,base+d) for d in offsets),"idle logic "+dst)


def join(report, mode):
    profiles, locate = lookup()
    wanted = requests()
    incident_map = incident(wanted)
    first = read("/learn/prediction.json")
    second = read("/review/prediction.json")
    check(first["fields"]==second["fields"] and first["shift"]==second["shift"], "changed shift or support")
    model = first["fields"]
    shift = first["shift"]
    used = set()
    out = {}
    results = report["observed"] = {}
    for node,(source,alias) in wanted.items():
        x,y,dst,target = relative(alias,node)
        if dst in INNER and mode=="right":
            continue
        incoming = incident_map[node]
        require_arc(incoming,source)
        reject("unknown physical choice",require_arc,incoming+[source],source)
        reject("unknown physical choice",require_arc,[s for s in incoming if s!=source],source)
        basis = locate(f"x{x}y{y}z0")[0]+(shift if x==40 else 0)
        offsets = model[dst]
        positions = [basis+d for d in offsets]
        check(used.isdisjoint(positions) and len(set(positions))==len(positions),"ownership")
        used.update(positions)
        rows = {}
        sites = Counter()
        stats = results[dst] = Counter(bits=len(positions))
        for group in ("learn","review"):
            for i,u,v,key,code in read("/"+group+"/"+dst+".json"):
                check(rows.setdefault(tuple(key),code)==code,"source changed")
                if tuple(key)==target:
                    sites[u,v]+=1
                    stats[group]+=1
                    if (x,y)==(u,v):
                        stats[group+"_right"]+=1
        for src, known in profiles.get(dst,{}).items():
            check(src in rows and all(rows[src][offsets.index(d)]==b for d,b in known.items()),"prior conflict")
        expected = rows[target]
        check(any(expected) and list(rows.values()).count(expected)==1, "nonunique")
        stats.update(sites=len(sites), codes=len(rows), active=sum(expected))
        if x==40:
            live = {d for d,v in zip(offsets,expected,strict=True) if v}
            common = set(first["direct"][dst]) & set(second["direct"][dst])
            check(live<=common and stats["learn_right"] and stats["review_right"] and len(sites)>=3,
                  "right-hand choice")
            stats["joint_excluded"]=len(common-live)
        out[node] = dict(src=source, writes=list(zip(positions,expected,strict=True)),
                         positions=positions,codes=list(rows.values()))
    check_idle(model,{key:b for key,b in locations(locate).items() if key[1]},report)
    save("links",dict(links=out))
