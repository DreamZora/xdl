"""Identify discriminating experiments, not programmable settings."""
from collections import defaultdict, Counter
import json
from pathlib import Path
import re
import sys
import tomllib

from frames import check, parse, FRAMES, WIDTH
from pins import changes, at
from projection import frames
from trees import edges


def read(label):
    return json.loads(Path("/"+label+".json").read_bytes())


def by_history(missing, patterns, points, text):
    labels = read("history")
    check(len(set(labels))==len(labels)==233 and "yadan_monitor/timing-23" not in labels,"comparison set")
    options = defaultdict(list)
    selected = {}
    for net in text.split("\n\tnet ")[1:]:
        for a,b in edges(net):
            selected[b] = a
    origins = set(selected.values())
    active = defaultdict(int)
    all_changed = 0
    sample_bits = int.from_bytes(b"".join(points),"big")
    for i in range(len(labels)):
        payload = Path("/history",str(i)).read_bytes()
        check(len(payload)==FRAMES*WIDTH,"history size")
        all_changed |= int.from_bytes(payload,"big") ^ sample_bits
        for p in missing:
            patterns[p] |= ((payload[p//8] >> (7-p%8))&1) << i
        for a,b in edges(Path("/plans",str(i)).read_text()):
            if b in selected:
                active["receiver",b] |= 1<<i
                if a==selected[b]:
                    active["pair",b] |= 1<<i
            if a in origins:
                active["source",a] |= 1<<i
    for key,mask in active.items():
        if mask.bit_count() not in (0,len(labels)):
            options[mask].append(key)
    return options,all_changed


def category(name):
    label = name.split(".",1)[1]
    return re.sub(r"\d+","",label)


def main(report):
    check(Path("/revision.txt").read_text().strip()==sys.argv[1], "program")
    vendor = parse(Path("/subject.bit").read_bytes(),"yadan_monitor")
    image = frames(Path("/base.bit").read_bytes())
    text = Path("/subject.pnl").read_text()
    missing = changes(vendor,image)
    model = tomllib.loads(Path("/model.toml").read_text())
    active = {w["bit"]:w["value"] for s in model["sites"]+model["switches"] for w in s.get("writes",[])}
    check(len(active)==12707 and not missing & active.keys() and all(at(vendor,p) for p in missing),
          "not purely unknown highs")
    activity = {p:0 for p in missing}
    options,changed = by_history(missing,activity,vendor,text)
    covered = bytearray(FRAMES*WIDTH)
    for p in active:
        covered[p//8] |= 128 >> (p%8)
    external = changed & ~int.from_bytes(covered,"big")
    report.update(revision=sys.argv[1], positions=len(active), omitted=len(missing),
                  history=dict(samples=233,variable=external.bit_count(),
                               high=sum(word.bit_count()!=233 for word in activity.values())))
    book = read("globals")
    cal = {"persistence":dict(book["config"])}
    for key in ("sites","switches"):
        cal[key] = {p:v for row in book[key].values() for p,v in row}
    clock = read("clock")["links"]
    cal["clock"] = {p:v for s in clock.values() for p,v in s.get("writes",())}
    report["existing"] = {}
    for name,values in cal.items():
        report["existing"][name] = dict(size=len(values), present=len(values.keys()&active.keys()),
            missing=len(values.keys()&missing), wrong=sum(at(vendor,p)!=v for p,v in values.items()))
    idle = read("idle")
    report["prior_idle_overlap"] = {k:len(set(idle[k])&missing) for k in ("none","keeper")}
    anchors = {k.split("_")[0]:v["base"] for k,v in read("coordinates")["settings"].items() if k.endswith("clk0")}
    check(len(anchors)==2450,"reference anchors")
    origin = anchors["x1y56"]
    groups = defaultdict(set)
    for group in read("constants").values():
        for label,values in group.items():
            groups[label].update(p-origin for p in values["positions"])
    groups["L_enable"] = {int(p) for row in read("enable").values() for p in row}
    report["control_candidates"] = {k:len(missing.intersection(base+d for base in anchors.values() for d in v))
                                    for k,v in groups.items()}
    ledger = read("ledger")["rows"]
    uses = {s["dst"]:s for r in ledger for s in r["steps"]}
    located = defaultdict(set)
    for name,offset,sources in read("trained"):
        for prefix,base in anchors.items():
            point = base+offset
            if point not in missing:
                continue
            dst = prefix+"_"+name
            status = uses[dst]["status"] if dst in uses else "absent"
            located[point].add(name+":"+status)
    fx = {p for p,items in located.items() if len(items)==1 and re.fullmatch("fx[4-7]:pass", next(iter(items)))}
    report["ordinary_candidates"] = Counter("multiple" if len(s)!=1 else next(iter(s)) for s in located.values())
    candidate = {}
    for label,(src,dst,offsets) in read("arcs").items():
        for prefix,base in anchors.items():
            if f"{prefix}.{src},{prefix}.{dst};" not in text:
                continue
            for p in {base+d for d in offsets} & missing:
                candidate[p] = label
    report["same_arc"] = Counter(candidate.values())
    counts = Counter()
    frequencies = Counter()
    private = []
    for p in missing:
        mask = activity[p]
        other = options.get(mask,[])
        if p in cal["persistence"]:
            kind = "persistent"
        elif p in fx:
            kind = "FX"
        elif p in candidate:
            kind = "previous_arc"
        elif mask.bit_count()==233:
            kind = "constant_in_history"
        elif not mask:
            kind = "not_high_in_history"
        elif not other:
            kind = "unresolved"
        else:
            kind = "single_edge" if len(other)==1 else "confounded"
        counts[kind] += 1
        frequencies[mask.bit_count()] += 1
        private.append(dict(position=p,category=kind,history_hits=mask.bit_count(),correlations=other))
    check(sum(counts.values())==len(missing),"category census")
    report.update(candidates=counts,occurrences=frequencies)
    with Path("/out/hypotheses.json").open("x") as f:
        json.dump(private,f)


if __name__=="__main__":
    result = {}
    try:
        main(result)
    finally:
        print(json.dumps(result,indent=2))
