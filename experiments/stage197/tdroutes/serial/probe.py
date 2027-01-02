"""Separate inactive E5 levels from complete, unambiguous selector choices."""
from collections import Counter, defaultdict
import json
from pathlib import Path

from coverage import free
from e7 import geometry, idle_values, code
from frames import check, parse
import gaps
import learn
from separate import extract
from tiles import endpoints

E5 = (0,0,"local1")


def run(stats):
    blocks, order, mask, grid, used = geometry()
    profiles, locate = gaps.install()
    learn.extend(profiles)
    original = profiles["e5"]
    check(E5 in original and not any(original[E5].values()), "original code")
    keys = sorted(original[E5])
    groups = json.loads(Path("/files.json").read_bytes())
    review = Path("/candidate.json").exists()
    samples = defaultdict(list)
    cases = []
    check("yadan_monitor/timing-23" not in groups and len(set(groups))==(71 if review else 162),
          "independent cohort")
    for design in groups:
        text = (Path("/plans")/design).read_text()
        frames = b"".join(parse((Path("/images")/design).read_bytes(),design.split("/")[0]))
        active = {}
        for x,y,name,src in endpoints(text,{"e5":1},Counter()):
            active[x,y] = src
            sample = extract(frames,grid[x,y],blocks)
            samples[src].append((design,(x,y),sample))
        cases.append((frames,active))
    stats.update(layouts=len(cases), contacts=sum(map(len,samples.values())),
                 sources=len(samples), matched=len(samples[E5]), sites=len({s for _,s,_ in samples[E5]}))
    if not review:
        stable = mask
        seen = 0
        for src,rows in samples.items():
            first = rows[0][2]
            if src!=E5:
                seen |= first^samples[E5][0][2]
            for _,_,sample in rows:
                stable &= ~(sample^first)
        indices = [i for i,d in enumerate(order) if (stable&seen)>>i&1 and free(d,grid.values(),used)]
        idle = idle_values(cases,grid,[order[i] for i in indices])
        keys_new = sorted(order[i] for i in indices if len(idle[order[i]])==1)
        stats.update(candidates=len(indices),stable=len(keys_new))
        check(all(not (set(grid.values()) & {p+a-b for p in grid.values()})
                  for a in keys_new for b in keys_new if a!=b),"overlap")
        fields = sorted(keys+keys_new)
        level = idle_values(cases,grid,fields)
        rows = {src:code(items[0][2],[order.index(p) for p in fields]) for src,items in samples.items()}
        with Path("/out/candidate.json").open("x") as output:
            json.dump(dict(fields=fields,levels=[sorted(level[k]) for k in fields],
                           observed=sorted(rows.items())),output)
    else:
        candidate = json.loads(Path("/candidate.json").read_bytes())
        fields = candidate["fields"]
        rows = {tuple(k):tuple(v) for k,v in candidate["observed"]}
        level = idle_values(cases,grid,fields)
        check([sorted(level[k]) for k in fields]==candidate["levels"],"idle drift")
    indexes = [order.index(p) for p in fields]
    selected = rows[E5]
    equal = set()
    for src,items in samples.items():
        for _,_,sample in items:
            value = code(sample,indexes)
            if src in rows:
                check(value==rows[src],"unstable code")
            if src!=E5 and value==selected:
                equal.add(src)
    stats.update(width=len(fields), overlaps=len(equal), old_width=len(keys), set_bits=sum(selected),
                 idle_indistinguishable=all(v in level[k] for k,v in zip(fields,selected,strict=True)))
    check(len({s for _,s,_ in samples[E5]})>=2,"sample count")
    if review and not equal and not stats["idle_indistinguishable"] and any(selected):
        base = locate("x36y20z0")[0]
        positions = [base+d for d in fields]
        link = dict(src="x36y20_local1",positions=positions,codes=list(rows.values()),
                    writes=list(zip(positions,selected,strict=True)))
        with Path("/out/extra.json").open("x") as f:
            json.dump(dict(links={"x36y20_e5":link}),f)


if __name__=="__main__":
    stats = {}
    try:
        run(stats)
    finally:
        print(json.dumps(stats,indent=2))
