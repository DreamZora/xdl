"""Translate only the frozen off-target switch words onto actual driver/receiver pairs."""
from collections import Counter
from pathlib import Path
import json
import tomllib

from frames import check
from probes import classes
from readback import reject
from survey import keys


def verify(old, fresh, taken):
    check(old.items() < fresh.items(),"changed old value")
    extra = fresh.keys()-old.keys()
    check(extra.isdisjoint(taken),"another owner")
    return extra


def main(report):
    recipes = json.loads(Path("/previous/words.json").read_bytes())
    anchors = json.loads(Path("/coordinates.json").read_bytes())["settings"]
    graph = tomllib.loads(Path("/model.toml").read_text())
    claims = {w["bit"] for s in graph["sites"]+graph["switches"] for w in s.get("writes",())}
    edges = {s["to"]:s for s in graph["switches"]}
    steps = {s["dst"]:s for row in json.loads(Path("/ledger.json").read_bytes())["rows"] for s in row["steps"]}
    prior = {}
    for filename in ("ordinary","control"):
        prior.update(json.loads(Path("/"+filename+".json").read_bytes())["links"])
    incoming = {key:[] for key in edges}
    with Path("/full.dmp").open() as f:
        for line in f:
            start,sep,rest = line.partition(":")
            if sep:
                for end in rest.split():
                    if end in incoming:
                        incoming[end].append(start)
    aliases = 0
    links = {}
    observed = Counter()
    settings = {}
    for xy,dst,src in keys(Path("/target.pnl").read_text()):
        if (dst,src) not in classes():
            continue
        name = xy+"_"+dst
        edge = edges[name]
        check(name not in links and steps[name]["src"]==edge["from"],"unexpected source")
        ax,ay = map(int,xy[1:].split("y"))
        check(steps[name]["alias"]==f"x{ax+src[0]}y{ay+src[1]}_{src[2]}", "source spelling")
        word = recipes[dst]
        selected = word["requested"][json.dumps(src)]
        check(word["codes"].count(selected)==1, "code collision")
        base = anchors[xy+"_clk0"]["base"]
        physical = [base+p for p in word["positions"]]
        fresh = dict(zip(physical,selected,strict=True))
        old = {w["bit"]:int(w["value"]) for w in edge["writes"]}
        check(incoming[name].count(edge["from"])==1,"source edge")
        codes = word["codes"]
        if name in prior:
            ref = prior[name]
            level = [old[p] for p in ref["positions"]]
            check(ref["src"] == edge["from"] and ref["codes"].count(level)==1,"earlier alias")
            projected = [[full[physical.index(p)] for p in ref["positions"]] for full in codes]
            check(set(map(tuple,projected))==set(map(tuple,ref["codes"])),"lost choices")
            codes = [full for full,part in zip(codes,projected,strict=True) for _ in range(ref["codes"].count(part))]
            if dst in ("a1","a3"):
                check(edge["from"]==f"x{ax}y{ay-2}_n2beg6" if dst=="a1" else
                      edge["from"]==f"x{ax-2}y{ay}_e2beg4","end or midpoint")
                aliases += 1
        check(codes.count(selected)==1, "expanded collision")
        extra = verify(old,fresh,claims)
        claims.update(extra)
        settings.update({p:fresh[p] for p in extra})
        observed[dst] += 1
        links[name] = dict(src=edge["from"],positions=physical,codes=codes,writes=list(fresh.items()))
    check(len(links)==16,"unexpected receiver count")
    p = min(old)
    report["rejected"] = [reject("changed old value",verify,old,fresh|{p:1-old[p]},set()),
                          reject("another owner",verify,old,fresh,extra)]
    verify(old,fresh,set())
    report.update(aliases=aliases,switches=len(links),destinations=observed,added=len(settings),ones=sum(settings.values()),
                  positions=sum(len(v["positions"]) for v in links.values()))
    with Path("/out/upgrade.json").open("x") as out:
        json.dump(dict(upgrades=links),out)


if __name__=="__main__":
    result = {}
    try:
        main(result)
    finally:
        print(json.dumps(result,indent=2))
