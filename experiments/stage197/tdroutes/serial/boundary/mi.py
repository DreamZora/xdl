"""Separate MI3 source and destination observations across independent layouts."""
from collections import defaultdict,Counter
import json
from pathlib import Path
from frames import check
from longline import lookup, read, save, level, locations
from observations import cases,relative

def run(result):
    profiles,locate = lookup()
    arcs=read("/deltas.json")
    check(arcs["first_mi3"]==arcs["alternate_mi3"],"control mismatch")
    prev,name,deltas = arcs["first_mi3"]
    choices=profiles[name]
    fields=sorted(next(iter(choices.values())))
    additions=sorted(set(deltas)-set(fields))
    stats = result["candidate"]=dict(width=len(fields), new=len(additions), previous=len(choices))
    bases={xy:b for xy,b in locations(locate).items() if xy[1]}
    support=defaultdict(list)
    idle = Counter()
    for group in ("learn","review"):
        for i,label,pairs,raw in cases(group):
            active={}
            for a,b in pairs:
                if not b.endswith(".mi3"):
                    continue
                x,y,dst,key=relative(a.replace(".","_",1),b.replace(".","_",1))
                if (x,y) not in bases:
                    continue
                base=bases[x,y]
                code=[level(raw,base+p) for p in fields+additions]
                check((x,y) not in active,"duplicate")
                active[x,y]=key
                support[key].append(dict(x=x,y=y,i=i,label=label,code=code))
            for xy,b in bases.items():
                if xy not in active:
                    idle["count"]+=1
                    idle["hit"]+=sum(level(raw,b+p) for p in additions)
    result["inactive"] = idle
    summary=[]
    for key,rows in support.items():
        summary.append(dict(key=key, total=len(rows), sites=len({(r["x"],r["y"]) for r in rows}),
                            variants=len({tuple(r["code"]) for r in rows}),new=sum(sum(r["code"][len(fields):]) for r in rows)))
    check(idle["count"]==568120 and idle["hit"]==0, "unstable idle")
    check(len(support)==8 and all(row["variants"]==1 for row in summary), "changing source")
    selected = support[0,0,"w1end1"]
    check(len(selected)==80 and len({(r["x"],r["y"]) for r in selected})==38, "west references")
    save("info",summary)
    save("samples",[[k,v] for k,v in support.items()])
    stats.update(sources=len(support),unstable=sum(v["variants"]>1 for v in summary))
    stats.update(requested=len(selected), locations=len({(r["x"],r["y"]) for r in selected}),
                 total=sum(len(samples) for samples in support.values()),
                 same_site=sum((r["x"],r["y"])==(36,26) for r in selected))


if __name__=="__main__":
    result={}
    try:
        run(result)
    finally:
        print(json.dumps(result,indent=2))
