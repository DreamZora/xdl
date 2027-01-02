"""Fit two-track half-block selections without mounting timing-23 in any form."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

import check as reference
from frames import check, parse
from mesh import load, responses
from pins import at
from predict import predictor
from trees import edges, endpoints, connect, track


def train(locate):
    source = json.loads(Path("/m.json").read_bytes())
    m = {int(r):{int(p):v for p,v in row.items()} for r,row in source.items()}
    check(set(m)=={0,3} and len(m[0])==len(m[3])==5, "M selector")
    l = {}
    previous = defaultdict(dict)
    for name,offset,levels in json.loads(Path("/trained.json").read_bytes()):
        if name == "clk1":
            for key,level in levels:
                previous[tuple(key)][offset] = level
    positions = sorted(next(iter(previous.values())))
    check(len(positions)==6, "L selector")
    for label,key,bits in json.loads(Path("/reviewed.json").read_bytes()):
        if label == "clk1":
            check(tuple(key) not in previous, "previous source")
            previous[tuple(key)] = dict(zip(positions,bits,strict=True))
    for site in ("x2y3","x3y2","x19y30"):
        point = locate(site+"z0")[0]
        groups = responses(site)
        for mask in range(4):
            data,rails = load(site,"12",mask)
            for i,rail in enumerate(rails):
                changed = {p-point for p,_ in groups[5+i]}
                points = sorted(changed | (set(positions) if i else m[rail].keys()))
                values = {p:at(data,point+p) for p in points}
                if not i:
                    check(m[rail]==values, "M entry")
                else:
                    check(l.setdefault(rail,values)==values and len(values)==8, "L entry")
                    short = {p:values[p] for p in positions}
                    check(previous.setdefault((0,0,"gclk"+str(rail)),short) == short, "L prior")
    return [m,l], previous


def clock_fields(text):
    rows, terms, _ = endpoints(text,True)
    tree = connect(rows,terms)
    result = {}
    for pin,path in tree.items():
        if ".slice[" not in pin:
            continue
        point,z = re.fullmatch(r"(x\d+y\d+)\.slice\[([0-3])\]\.clk",pin).groups()
        rail = int(track(path))
        key = point,int(z)//2
        check(path[-4:-1]==(point+".gclk"+str(rail),point+".clk"+str(key[1]),point+".clk_s"+z),
              "incorrect end")
        check(result.setdefault(key,rail)==rail, "mixed rails")
    return result


def main(report):
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    lookup, old = train(locate)
    data = dict(settings={},polarities={})
    origin = locate("x1y56z0")[0]
    control = json.loads(Path("/controls.json").read_bytes())
    for x in range(1,40):
        if not x%8:
            continue
        for y in range(1,71):
            point = f"x{x}y{y}"
            base = locate(point+"z0")[0]
            for z in "0123":
                bit,value = control[z][0]
                data["polarities"][point+"_clk_s"+z] = [base+bit-origin,value]
            for half,table in enumerate(lookup):
                data["settings"][point+"_clk"+str(half)] = dict(base=base, width=len(table[0]))
    report.update(checked=Counter(), relays=Counter(), wrong=Counter())
    relays = [defaultdict(set), defaultdict(set)]
    files = sorted(Path("/history").glob("*/*"))
    check(len(files)==233 and not any(f.name=="timing-23" and f.parent.name=="yadan_monitor" for f in files),
          "history separation")
    for file in files:
        image = parse(Path("/images",file.parent.name,file.name).read_bytes(),file.parent.name)
        text = file.read_text()
        active = clock_fields(text)
        for (site,half),rail in active.items():
            base = locate(site+"z0")[0]
            label = "ML"[half]
            report["checked"][label] += 1
            code = lookup[half][rail]
            if any(at(image,p+base)!=v for p,v in code.items()):
                report["wrong"][label] += 1
        for net in text.split("\n\tnet ")[1:]:
            if net.startswith("clk_dup_1\n"):
                continue
            for src,dest in edges(net):
                if not (match:=re.fullmatch(r"(x\d+y\d+)\.clk([01])",dest)):
                    continue
                site,n = match.groups()
                half = int(n)
                check((site,half) not in active, "clock/relay conflict")
                label = "ML"[half]
                report["relays"][label] += 1
                base = locate(site+"z0")[0]
                code = tuple(at(image,base+p) for p in sorted(lookup[half][3]))
                relays[half][src.split(".",1)[1]].add(code)
                if any(tuple(t[p] for p in sorted(t))==code for t in lookup[half].values()):
                    report["wrong"]["relay_alias"] += 1
    report["relay_sources"] = [len(items) for items in relays]
    check(not report["wrong"], "cross-layout disagreement")
    data["books"] = []
    for i,fields in enumerate(lookup):
        offsets = sorted(fields[3])
        alternatives = {tuple(row[p] for p in offsets) for row in fields.values()}
        alternatives.update(code for possibilities in relays[i].values() for code in possibilities)
        data["books"].append(dict(offsets=offsets, codes=sorted(alternatives), target=[fields[3][p] for p in offsets]))
    report["code_counts"] = [len(book["codes"]) for book in data["books"]]
    with Path("/out/halves.json").open("x") as out:
        json.dump(data,out)


if __name__ == "__main__":
    report = {}
    try:
        main(report)
    finally:
        print(json.dumps(report,indent=2))
