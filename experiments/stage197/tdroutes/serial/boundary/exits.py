"""Verify pass use from separate layouts, retaining each distinct physical switch."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys
import tomllib

from frames import check
from longline import read, save, lookup, locations, level
from observations import cases, relative
from ownership import truth, endpoints, PORTS
from tiles import split


def word(values):
    return {v["bit"]:int(v["value"]) for v in values["writes"]}


def switches():
    table = tomllib.loads(Path("/prior.toml").read_text())
    current = {e["to"]:e for e in table["switches"] if "pass_"+e["to"] in e.get("claims",{})}
    check(len(current)==38,"pass count")
    ledger = {s["dst"]:s["src"] for row in read("/ledger.json")["rows"]
              for s in row["steps"] if s["status"]=="pass"}
    check(ledger=={dst:sw["from"] for dst,sw in current.items()}, "ledger")
    for dst,sw in current.items():
        pool="pass_"+dst
        check(sw["claims"]=={pool:1} and table["pools"][pool]==1,"pass occupancy")
    used = {w["bit"] for s in table["sites"]+table["switches"] for w in s.get("writes",())}
    check(len(used)==12707, "prior coverage")
    return {dst:sw for dst,sw in current.items() if split(dst)[2] in PORTS}, used


def offsite(profiles,locate,report):
    # The divider loop skipped the divider's first area draft. For
    # this experiment use the two target-free serial cohorts instead.
    fields = read("/fields.json")
    offsets = {}
    for name in PORTS:
        z,lane = divmod(int(name[-1]),2)
        offset, = next(iter(profiles[name].values()))
        choices = {(0,0,k+name[-1]):{offset:1} for k in "abcd"}
        choices[(0,0,f"slice[{z}].fx[{lane}]")] = {offset:0}
        check(profiles[name]==choices, "source model")
        offsets[name] = offset
    report["samples"] = counts = {name:Counter() for name in PORTS}
    support = defaultdict(Counter)
    bases = {xy:b for xy,b in locations(locate).items() if xy[1]}
    for group in ("learn","review"):
        for i,_,edges,raw in cases(group):
            text = Path("/history",str(i)).read_text()
            declarations = set()
            for block in re.findall(r"feedthroughs\s*\{([^}]*)\}",text):
                declarations.update(item.strip() for item in block.strip().splitlines())
            active = {}
            for a,b in edges:
                if ".fx" not in b:
                    continue
                x,y,name,key=relative(a.replace(".","_",1),b.replace(".","_",1))
                if (x,y) not in bases or name not in PORTS:
                    continue
                check((x,y,name) not in active and key in profiles[name], "duplicate or unknown")
                active[x,y,name] = value = profiles[name][key][offsets[name]]
                if value:
                    z,lane = divmod(int(name[-1]),2)
                    pin=key[2][0]
                    token=f"x{x}y{y}_{z}({pin}{lane}.fx{lane})"
                    check(token in declarations,"undeclared pass")
                    _,rows = endpoints(f"x{x}y{y}_{name}",locate,fields)
                    check(all(level(raw,p)==v for p,v in truth(rows,pin).items()), "non-identity")
                    support[x,y,name][pin]+=1
                    counts[name]["passes"]+=1
                else:
                    counts[name]["logic"]+=1
            for (x,y),base in bases.items():
                for name,p in offsets.items():
                    expected = active.get((x,y,name))
                    if expected is None:
                        counts[name]["unused"]+=1
                    check(level(raw,base+p)==(expected or 0),"activation")
    return support


def proposal(report):
    profiles,locate = lookup()
    fields = read("/fields.json")
    relevant,used = switches()
    support = offsite(profiles, locate, report)
    extra = {}
    original = len(used)
    stats = report["exits"] = Counter()
    witnesses = report["support"] = []
    for dst,sw in relevant.items():
        x,y,name = split(dst)
        u,v,src = split(sw["from"])
        check((x,y)==(u,v) and src[0] in "abcd" and src[1:]==name[2:], "input pin")
        base,rows = endpoints(dst,locate,fields)
        check(word(sw)==truth(rows,src[0]) and len(sw["writes"])==16,"pass truth")
        (p,value), = profiles[name][0,0,src].items()
        check(value==1 and base+p not in used, "occupied position")
        count = report["samples"][name]
        check(min(count.values())>0, "insufficient support")
        addresses = [point for point,hits in support.items() if point[2]==name and hits[src[0]]]
        check(len(addresses)>=2,"insufficient independent references")
        sites = support[x,y,name]
        witnesses.append(dict(locations=len(addresses),same_site=sum(sites.values()),same_pin=sites[src[0]]))
        extra[dst] = [[base+p,value]]
        stats[name]+=1
        used.add(base+p)
    check(stats==dict(fx4=3,fx5=2,fx6=1,fx7=4) and len(used)==original+10,"scope")
    report["previous"]=original
    report["new_exits"]=len(extra)
    save("exits",dict(exits=extra))


if __name__=="__main__":
    report={}
    try:
        proposal(report)
    finally:
        print(json.dumps(report,indent=2))
