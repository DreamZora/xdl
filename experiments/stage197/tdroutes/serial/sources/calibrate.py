"""Measure each named arc by itself. A correlation is not a switch address."""
from collections import Counter,defaultdict
import json
from pathlib import Path
import re

from frames import check,parse
from opens import PROBES,plans,positions,read,samples
from pins import at,changes
from tiles import endpoints


def physical(text):
    body = re.sub(r"phyID=\d+","phyID",text[text.index("Pnl Version:"):])
    return re.sub(r"^\s*(?:MACRO:|INIT_LUT\w+=).+$",lambda m:m[0].upper(),body,flags=re.M)


def observed(label,role,expected):
    name = label+"_"+role
    check(Path("/requested",name+".pnl").read_text()==expected,"probe drift")
    root = Path("/vendor",name)
    log = (root/"td.log").read_text(errors="replace")
    check(read(root/"sample.json")["steps"][0]["exit_code"]==0 and
          not re.search("error:|warning:",log,re.I) and
          'start command "read_adc ./original.adc"' in log and 'start command "route' not in log,
          "tool diagnostic "+name)
    actual = (root/"td/check.pnl").read_text()
    check(physical(actual)==physical(expected),"not a single-edge change "+name)
    return parse((root/"td/design.bit").read_bytes(),"yadan_monitor")


def probes(index,grid,result):
    jobs = samples(index)
    learned = {}
    visits = defaultdict(set)
    cut_sizes = result["changed_bits"] = Counter()
    for label,group in jobs.items():
        if label.isdigit():
            original = Path("/history",label+".bin").read_bytes()
        else:
            original = b"".join(parse(Path("/history",label+".bit").read_bytes(),"yadan_monitor"))
        for role,expected in plans(label,group):
            image = observed(label,role,expected)
            if role in ("base","restore"):
                check(b"".join(image)==original, "different original frame")
                if role=="base":
                    reference = image
                continue
            j = int(role[3:])
            dst = group[j]
            site = dst.partition("_")[0]
            delta = changes(reference,image)
            check(delta and all(at(reference,p)==1 for p in delta), "unexpected transition")
            offsets = sorted(p-grid[site] for p in delta)
            check(learned.setdefault(j,offsets)==offsets, "inconsistent single edge")
            visits[j].add(site)
            cut_sizes[len(delta)]+=1
    check(len(learned)==7 and all(len(v)==3 for v in visits.values()),"not enough samples")
    check(read("/prior.json")["middle_local"]==["fx7","d0",learned[0]],"old intervention differed")
    result.update(restored=len(jobs),probes=len(learned))
    return learned


def bits(data,base,offsets):
    return tuple((data[(base+d)//8]>>(7-(base+d)%8))&1 for d in offsets)


def verify(index,grid,learned,result):
    modes = {d for group in read("/modes.json").values() for opts in group.values()
             for rows in opts.values() for d,_ in rows}
    prior = index["positions"]
    new = defaultdict(set)
    for j,(dst,_) in enumerate(PROBES):
        extra = set(learned[j])-set(prior[dst])
        check(extra,"no extra field")
        new[dst].update(extra)
    reserved = {v for row in prior.values() for v in row}|modes
    extras = [anchor+d for anchor in grid.values() for ds in new.values() for d in ds]
    occupied = set(extras)
    check(len(grid)==2450 and len(occupied)==len(extras) and min(occupied)>=0 and max(occupied)<1259*3904,
          "duplicate field")
    check(not any(anchor+d in occupied for anchor in grid.values() for d in reserved),"earlier owner")
    raw = [Path("/history",str(i)+".bin").read_bytes() for i in range(233)]
    choices = {}
    stats = result["owners"] = {}
    for name,additional in sorted(new.items()):
        fields = sorted(set(prior[name])|additional)
        old = [fields.index(p) for p in prior[name]]
        rows = defaultdict(set)
        active = defaultdict(set)
        for src,i,net,dst,word in index["rows"][name]:
            site = dst.partition("_")[0]
            active[i].add(site)
            value = bits(raw[i],grid[site],fields)
            check([value[j] for j in old]==word, "old word differs")
            rows[tuple(src)].add(value)
        idle = {bits(data,anchor,additional) for i,data in enumerate(raw) for site,anchor in grid.items()
                if site not in active[i]}
        stats[name] = dict(added=len(additional),observed=len(index["rows"][name]),idle_codes=len(idle))
        check(idle=={(0,)*len(additional)}, "unused level "+name)
        choices[name] = dict(offsets=fields,prior=prior[name],rows=rows)
    for label in read("/detours.json")["edited"]:
        td = Path("/detours",label,"td")
        text = (td/"check.pnl").read_text()
        body = b"".join(parse((td/"design.bit").read_bytes(),"yadan_monitor"))
        for x,y,name,key in endpoints(text,choices,Counter()):
            entry = choices[name]
            entry["rows"][key].add(bits(body,grid[f"x{x}y{y}"],entry["offsets"]))
    for j,(dst,source) in enumerate(PROBES):
        owner = choices[dst]
        word, = owner["rows"][source]
        check([d for d,v in zip(owner["offsets"],word,strict=True) if v]==learned[j], "observed intervention")
    for key,owner in choices.items():
        check(all(len(values)==1 for values in owner["rows"].values()),"unstable codes "+key)
        stats[key]["spellings"]=len(owner["rows"])
        owner["rows"] = [[k,next(iter(v))] for k,v in sorted(owner["rows"].items())]
    with Path("/out/choices.json").open("x") as output:
        json.dump(choices,output)


if __name__=="__main__":
    report = {}
    try:
        index = read("/index.json")
        grid = positions()
        verify(index,grid,probes(index,grid,report),report)
    finally:
        print(json.dumps(report,indent=2))
