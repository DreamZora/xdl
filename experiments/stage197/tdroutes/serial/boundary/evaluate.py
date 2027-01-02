"""Leave the target stream and the three right-edge words out of alignment fitting."""
from collections import Counter, defaultdict
import re
from columns import geometry
from edge_check import requests, cases, relative
from frames import check
from longline import read, save, level, locations, lookup, reserved
from separate import window, extract
from tiles import tile

RIGHT = {"w2beg0","e6beg1","s6beg1"}
INNER = {"e7","clk0"}
WIDTH = 1259*3904


def collect(group, profiles, locate, goals, report):
    layout = {}
    known = []
    signals = defaultdict(list)
    for i,name,graph,raw in cases(group):
        actual = defaultdict(dict)
        for a,b in graph:
            a,b = a.replace(".","_",1),b.replace(".","_",1)
            x,y,dst,key = relative(a,b)
            if x==40 and re.fullmatch("[nsew][126]beg[0-9]+",dst) and dst not in RIGHT:
                origin = locate(f"x{x}y{y}z0")[0]
                row = profiles.get(dst,{}).get(key)
                if row and any(row.values()) and sum(v==row for v in profiles[dst].values())==1:
                    known.extend((raw,origin+d,v) for d,v in row.items())
            if dst in goals and (x==40 or tile(x,y)):
                check((x,y) not in actual[dst],"duplicate")
                actual[dst][x,y]=key
                signals[dst].append((i,x,y,key))
        layout[i] = (raw,actual)
    report["files"]=len(layout)
    return layout,known,signals


def align(observations, locate, prior, report):
    found = []
    scores = report["align"] = Counter()
    candidates = [prior["shift"]] if prior is not None else geometry(locate)
    for shift in candidates:
        scores["checked"] += 1
        if all(0<=p+shift<WIDTH and level(raw,p+shift)==v for raw,p,v in observations):
            found.append(shift)
    scores["found"]=len(found)
    scores["known"]=len(observations)
    if len(found)!=1:
        return None
    shift, = found
    scores["wrong_original"]=sum(level(raw,p)!=v for raw,p,v in observations if 0<=p<WIDTH)
    scores["off_by_one"]=sum(level(raw,p+shift+1)!=v for raw,p,v in observations)
    return shift


def infer(dst, blocks, order, mask, bases, forbidden, signals, layout, stats):
    rows = defaultdict(list)
    for i,x,y,key in signals:
        if x!=40:
            rows[key].append(extract(layout[i][0],bases[x,y],blocks))
    for group in rows.values():
        for value in group[1:]:
            mask &= ~(value^group[0])
    hot = 0
    for group in rows.values():
        hot |= group[0]
    mask &= hot
    variables = []
    while mask:
        n = mask.bit_length()-1
        mask ^= 1<<n
        delta = order[n]
        if all(0<=p+delta<WIDTH and p+delta not in forbidden for p in bases.values()):
            variables.append(delta)
    stats["possible"] = len(variables)
    for data, used in layout.values():
        for site,p in bases.items():
            if site not in used[dst]:
                variables = [d for d in variables if not level(data,p+d)]
    return sorted(variables)


def study(group,report):
    prior = read("/prediction.json") if group=="review" else None
    profiles,locate=lookup()
    wanted=requests()
    goals = {}
    for node,(source,alias) in wanted.items():
        x,y,dst,key = relative(alias,node)
        goals[dst] = x,y,key
    layout,known,signals = collect(group,profiles,locate,goals,report)
    shift = align(known,locate,prior,report)
    bases = {xy:b for xy,b in locations(locate).items() if xy[1]!=0}
    fixed = reserved(profiles,locate)
    forbidden = {b+p for b in bases.values() for p in fixed}
    if prior is None:
        blocks,order,mask = window(locate,profiles)
        low = -min(bases.values())
        high = WIDTH-max(bases.values())
        blocks = [(max(a,low),min(a+b,high)-max(a,low)) for a,b in blocks if min(a+b,high)>max(a,low)]
        order = [p for a,b in blocks for p in reversed(range(a,a+b))]
        mask = (1<<len(order))-1
    model = {}
    extra = {}
    for dst,(u,v,target) in goals.items():
        stats = report[dst] = Counter()
        offsets = sorted(next(iter(profiles[dst].values()))) if dst in profiles else []
        stats["known"]=len(offsets)
        if prior is not None:
            offsets = prior["fields"][dst]
        else:
            offsets.extend(infer(dst,blocks,order,mask,bases,forbidden,signals[dst],layout,stats))
        if dst in RIGHT:
            anchor=locate(f"x{u}y{v}z0")[0]+shift
            keep=[p for p in offsets if 0<=anchor+p<WIDTH]
            stats["excluded"]=len(offsets)-len(keep)
            offsets=keep
        model[dst]=offsets
        stats["total"]=len(offsets)
        variants = defaultdict(set)
        observed = []
        for i,x,y,key in signals[dst]:
            if x==40 and shift is None:
                continue
            base = (locate(f"x{x}y{y}z0")[0]+shift) if x==40 else bases[x,y]
            if any(not 0<=base+d<WIDTH for d in offsets):
                stats["outside"]+=1
                continue
            code = tuple(level(layout[i][0],base+d) for d in offsets)
            variants[key].add(code)
            observed.append((i,x,y,key,code))
            if key==target:
                stats["source"]+=1
                if x==u and y==v:
                    stats["selected"]+=1
        stats["unstable"] = sum(len(rows)>1 for rows in variants.values())
        stats["sources"] = len(variants)
        if variants[target]:
            sample=next(iter(variants[target]))
            stats["active"]=sum(sample)
            stats["matches"]=sum(sample in rows for rows in variants.values())
        if dst in RIGHT and shift is not None:
            anchor=locate(f"x{u}y{v}z0")[0]+shift
            word = (1<<WIDTH)-1
            for i,(data,used) in layout.items():
                bits=int.from_bytes(data,"big")
                word &= bits if used[dst].get((u,v))==target else ~bits
                if (u,v) not in used[dst] and all(0<=anchor+d<WIDTH for d in offsets):
                    stats["idle_wrong"] += sum(level(data,anchor+d) for d in offsets)
            live = []
            while word:
                p = word.bit_length()-1
                live.append(WIDTH-1-p-anchor)
                word ^= 1<<p
            stats["matching_ones"] = len(live)
            stats["unique_additional"] = len(set(live)-set(offsets))
            extra[dst]=live
        save(dst,observed)
    save("prediction",dict(shift=shift,fields=model,direct=extra))
