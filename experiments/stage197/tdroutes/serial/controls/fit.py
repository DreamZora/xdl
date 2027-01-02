"""Disjoint selector offsets: same-driver agreement and an independent idle grid."""
from itertools import groupby
import json
from pathlib import Path

from frames import check
from separate import window, extract
from tiles import tile


def geometry(locate, profiles):
    fixed = {p for pairs in json.loads(Path("/controls.json").read_text()).values() for p,_ in pairs}
    fixed.update(p for group in json.loads(Path("/constants.json").read_text()).values()
                 for val in group.values() for p in val["positions"])
    fixed.update(p for rows in json.loads(Path("/fields.json").read_text()).values() for p in rows)
    origin = locate("x1y56z0")[0]
    for z in (0,1):
        fixed.update(locate(f"x1y56z{z}"))
    grid = {(x,y): locate(f"x{x}y{y}z0")[0] for x in range(1,40) for y in range(1,71) if tile(x,y)}
    old = {p for choices in profiles.values() for p in next(iter(choices.values()))}
    check(len(old)==1042 and len(grid)==2450, "frozen selectors")
    reserved = {base+d for d in old | {p-origin for p in fixed} for base in grid.values()}
    _, order, _ = window(locate, profiles)
    allowed = [d for d in order if all(0 <= b+d < 1259*3904 and b+d not in reserved for b in grid.values())]
    blocks, positions = [], []
    for _, cluster in groupby(enumerate(sorted(allowed)), lambda item:item[1]-item[0]):
        run = [d for _,d in cluster]
        blocks.append((run[0],len(run)))
        positions.extend(reversed(run))
    return grid, blocks, positions


def bits(data, base, positions):
    return tuple((data[(base+d)//8] >> (7-(base+d)%8)) & 1 for d in positions)


def fields(grid, blocks, order, samples, archive, start):
    active = set()
    mask = (1<<len(order))-1
    ever = 0
    always = mask
    for rows in samples.values():
        first = None
        for i, xy in rows:
            active.add((i,xy))
            if i >= start:
                continue
            word = extract(archive[i], grid[xy], blocks)
            if first is not None:
                mask &= ~(word ^ first)
            first = word
            always &= word
            ever |= word
    possible = (ever ^ always) & mask
    selected = [d for n,d in enumerate(order) if (possible >> n) & 1]
    idle = {}
    for d in selected:
        values = set()
        for i, data in enumerate(archive[:start]):
            for xy, base in grid.items():
                if (i,xy) not in active:
                    values.add((data[(base+d)//8] >> (7-(base+d)%8)) & 1)
                    if len(values)>1:
                        break
            if len(values)>1:
                break
        if len(values)==1:
            idle[d] = values.pop()
    for i in range(start, len(archive)):
        for xy, base in grid.items():
            if (i,xy) not in active:
                check(bits(archive[i], base, idle) == tuple(idle.values()), "idle changed in review")
    return idle
