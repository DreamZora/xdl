"""Recover missing A0 selectors on 162 layouts; mount 71 different layouts for review."""
from collections import Counter, defaultdict
import json
from pathlib import Path

from coverage import free
from e7 import geometry, idle_values
from frames import check
import gaps
from separate import extract
from tiles import endpoints

DRIVER = (0,0,"n2end6")
OTHER = (0,0,"e2mid7")
ALIAS = (0,-1,"n2mid6")


def widen(report):
    blocks, order, mask, grid, used = geometry()
    old,_ = gaps.install()
    fields = sorted(next(iter(old["a0"].values())))
    check(len(fields)==10, "A0 scope")
    for offset in json.loads(Path("/e5.json").read_bytes())["fields"]:
        used.update(p+offset for p in grid.values())
    review = Path("/candidate.json").exists()
    samples = defaultdict(list)
    images = []
    for i in (range(162,233) if review else range(162)):
        raw = Path("/archive",f"{i}.bin").read_bytes()
        text = Path("/cases",f"{i}.pnl").read_text()
        check(len(raw)==1259*488, "main image size")
        active = set()
        for x,y,name,k in endpoints(text,{"a0":1},Counter()):
            check((x,y) not in active, "A0 driver")
            active.add((x,y))
            samples[k].append((i,(x,y),extract(raw,grid[x,y],blocks)))
        images.append((raw,active))
    report.update(layouts=len(images), sources=len(samples), contacts=sum(map(len,samples.values())),
                  old_width=len(fields))
    if not review:
        stable = mask
        discriminating = 0
        for group in samples.values():
            first = group[0][2]
            discriminating |= first ^ samples[DRIVER][0][2]
            for _,_,bits in group[1:]:
                stable &= ~(bits ^ first)
        candidates = [d for i,d in enumerate(order) if ((stable & discriminating)>>i)&1
                      and free(d,grid.values(),used)]
        inactive = idle_values(images,grid,candidates)
        anchors = set(grid.values())
        eligible = [d for d in candidates if len(inactive[d])==1]
        additions = []
        for d in sorted(eligible):
            bit = order.index(d)
            # One correlated change in a rare input is insufficient evidence
            # of ownership. Apply the same per-level criteria as separate.py.
            files = [set(),set()]
            sites = [set(),set()]
            for items in samples.values():
                for i,xy,values in items:
                    side = (values >> bit) & 1
                    files[side].add(i)
                    sites[side].add(xy)
            if min(map(len,files))>=2 and min(map(len,sites))>=3:
                additions.append(d)
        check(len({base+d for base in anchors for d in additions})==len(anchors)*len(additions),
              "spatial overlap")
        report.update(candidates=len(candidates), stable_idle=len(eligible),extra=len(additions))
        previous = {}
    else:
        candidate = json.loads(Path("/candidate.json").read_bytes())
        additions = candidate["extra"]
        previous = {tuple(k):tuple(word) for k,word in candidate["observed"]}
        check(all(free(d,grid.values(),used) for d in additions), "new owner conflict")
    inactive = idle_values(images,grid,additions)
    check(all(len(inactive[d])==1 for d in additions), "inactive bits varied")
    idle = [next(iter(inactive[d])) for d in additions]
    if review:
        check(idle==candidate["idle"], "idle changed")
    offsets = sorted(fields+additions)
    # The neighborhood search excludes its own anchors. A0's old offsets
    # include those anchors; read the complete word directly from each file.
    def read(i, xy, fields):
        image = images[i-162 if review else i][0]
        positions = [grid[xy]+d for d in fields]
        return tuple((image[p//8] >> (7-p%8)) & 1 for p in positions)

    old_word = {k:read(*items[0][:2],fields) for k,items in samples.items()}
    check(old_word[DRIVER]==old_word[OTHER]==old_word[ALIAS], "lost competing predecessors")
    for k,items in samples.items():
        for i,xy,_ in items:
            level = read(i,xy,offsets)
            check(previous.setdefault(k,level)==level, "word drift")
    check(previous[DRIVER]==previous[ALIAS]!=previous[OTHER], "not disambiguated")
    matches = {k for k,value in previous.items() if value==previous[DRIVER]}
    check(matches=={DRIVER,ALIAS}, "additional A0 ambiguity")
    report.update(width=len(offsets), aliases=len(matches), opposing_sources=[len(samples[k])
                  for k in (DRIVER,ALIAS,OTHER)], idle_tiles=sum(len(grid)-len(group) for _,group in images))
    with Path("/out","verified.json" if review else "candidate.json").open("x") as f:
        json.dump(dict(extra=additions,fields=offsets,observed=sorted(previous.items()),idle=idle),f)


if __name__=="__main__":
    result = {}
    try:
        widen(result)
    finally:
        print(json.dumps(result,indent=2))
