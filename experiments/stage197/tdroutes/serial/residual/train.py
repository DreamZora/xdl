"""Extract complete wire words from paired single-edge changes and independent histories."""
from collections import Counter,defaultdict
import json
from pathlib import Path
import re

from frames import check, parse
from pins import at, changes
from probes import jobs, controls, edit, classes


def physical(text):
    text = re.sub(r"phyID=\d+","phyID",text[text.index("Pnl Version:"):])
    return re.sub(r"^\s*(?:MACRO:|INIT_LUT\w+=).+$", lambda m:m[0].upper(), text, flags=re.M)


def measure(report,anchors):
    selected = jobs()
    labels = json.loads(Path("/history.json").read_bytes())
    seen = defaultdict(list)
    offsets = defaultdict(set)
    stats = report["controls"] = Counter()
    for i,group in selected.items():
        text = Path("/plans",str(i)).read_text()
        data = Path("/history",str(i)).read_bytes()
        check(len(data)==1259*488,"image size")
        original = [data[j:j+488] for j in range(0,len(data),488)]
        for name,selection in controls(group).items():
            tag=f"s{i:03d}_{name}"
            root=Path("/observed",tag)
            check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"]==0,"exit")
            log=(root/"td.log").read_text(errors="replace")
            check(not re.search("error:|warning:",log,re.I) and "Build number = 6.2.3.218141" in log
                  and 'start command "route' not in log,"reloaded diagnostics")
            intended=edit(text,selection)
            check(intended==Path("/requested",tag+".pnl").read_text(),"request changed")
            check(physical(intended)==physical((root/"td/check.pnl").read_text()),"reloaded PNL changed")
            current=parse((root/"td/design.bit").read_bytes(),labels[i].split("/")[0])
            moved=changes(original,current)
            if selection is None:
                check(not moved,"unmodified layout drift")
                stats[name] += 1
                continue
            xy,key=selection
            check(all(at(original,p)==1 for p in moved),"unexpected transition")
            values={p-anchors[xy] for p in moved}
            seen[key].append((i,xy,values))
            offsets[key[0]].update(values)
            stats["cut"] += 1
    check(seen.keys()==classes(),"missing cases")
    for key,[(i,a,word),(j,b,peer)] in seen.items():
        check(i!=j and a!=b,"same witness")
        check(word==peer and word,"inconsistent word")
    return offsets, {key:items[0][-1] for key,items in seen.items()}


def observe(report,anchors,offsite,known):
    history = json.loads(Path("/index.json").read_bytes())
    check(history["cases"]==json.loads(Path("/history.json").read_bytes()),"order")
    candidates = defaultdict(dict)
    requested = defaultdict(dict)
    labels = {d for d,_ in classes()}
    for dst in sorted(labels):
        prior = history["positions"][dst]
        offsets = sorted(set(prior)|offsite[dst])
        check(len(offsets)>len(prior),"no additional fields")
        sites=defaultdict(dict)
        for key,i,net,name,values in history["rows"][dst]:
            xy = name.split("_")[0]
            check(xy in anchors and xy not in sites[i],"ambiguous site")
            sites[i][xy]=tuple(key),tuple(values)
        selected = {}
        stats=report.setdefault("contacts",{}).setdefault(dst,Counter())
        stats["previous"]=len(prior)
        stats["positions"]=len(offsets)
        new = set(offsets)-set(prior)
        for i in range(233):
            raw=Path("/history",str(i)).read_bytes()
            for xy,(key,values) in sites[i].items():
                row = {p:(raw[(anchors[xy]+p)//8]>>(7-(anchors[xy]+p)%8))&1 for p in offsets}
                check(tuple(row[p] for p in prior)==values,"old code drift")
                check(selected.setdefault(key,row)==row, "inconsistent source")
                stats["observations"]+=1
                if (dst,key) in known:
                    check({p for p,v in row.items() if v}==known[dst,key],"other enabled settings")
                    stats["same_sources"]+=1
            for xy,anchor in anchors.items():
                if xy not in sites[i]:
                    check(not any((raw[(anchor+p)//8]>>(7-(anchor+p)%8))&1 for p in new),"idle effect")
                    stats["inactive"] += 1
        stats["sources"]=len(selected)
        for name,source in sorted(known):
            if name==dst:
                row=selected[source]
                same=[k for k,v in selected.items() if v==row]
                stats["ambiguous"] += int(len(same)>1)
                requested[dst][json.dumps(source)] = list(row.values())
        candidates[dst]=dict(positions=offsets, codes=sorted({tuple(v.values()) for v in selected.values()}),
                             requested=requested[dst])
    with Path("/out/words.json").open("x") as f:
        json.dump(candidates,f)


def main(report):
    coordinates=json.loads(Path("/coordinates.json").read_bytes())["settings"]
    anchors={s.split("_")[0]:v["base"] for s,v in coordinates.items() if s.endswith("clk0")}
    offsite,known=measure(report,anchors)
    observe(report,anchors,offsite,known)


if __name__=="__main__":
    result = {}
    try:
        main(result)
    finally:
        print(json.dumps(result,indent=2))
