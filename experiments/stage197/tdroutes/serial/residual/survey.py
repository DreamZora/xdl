"""Select cross-site diagnostic tasks only; this reader does not emit any device settings."""
from collections import defaultdict,Counter
import json
from pathlib import Path
import re

from frames import check
from trees import edges


def data(k):
    return json.loads(Path("/"+k+".json").read_bytes())


def keys(text):
    for src,dst in edges(text):
        a,x = src.split(".",1)
        b,y = dst.split(".",1)
        u,v = map(int,re.fullmatch(r"x(\d+)y(\d+)",a).groups())
        i,j = map(int,re.fullmatch(r"x(\d+)y(\d+)",b).groups())
        yield b,y,(u-i,v-j,x)


def main():
    points = [row for row in data("hypotheses") if row["category"] in ("unresolved","not_high_in_history")]
    anchors = {k.split("_")[0]:v["base"] for k,v in data("coordinates")["settings"].items() if k.endswith("clk0")}
    xs = abs(anchors["x2y56"]-anchors["x1y56"])//3904
    ys = abs(anchors["x1y55"]-anchors["x1y56"])
    raw = list(keys(Path("/subject.pnl").read_text()))
    destinations = defaultdict(list)
    for xy,label,src in raw:
        destinations[xy].append((label,src))
    offsets = defaultdict(list)
    for i,row in enumerate(points):
        p = row["position"]
        f,b = divmod(p,3904)
        for xy,base in anchors.items():
            weight = abs(f-base//3904)/xs+abs(b-base%3904)/ys
            if weight < 1.85 and xy in destinations:
                offsets[p-base].append((i,xy))
    sample = list(anchors)
    size = len(sample)
    masks = {t:1<<n for n,t in enumerate(sample)}
    active = defaultdict(lambda:defaultdict(int))
    history = data("history")
    observed = defaultdict(list)
    for i in range(len(history)):
        by_edge = defaultdict(int)
        for pos,dst,src in keys(Path("/plans",str(i)).read_text()):
            if pos in masks:
                by_edge[dst,src] |= masks[pos]
        for (dst,src),bits in by_edge.items():
            active[dst][src] |= bits << (i*size)
        payload = Path("/history",str(i)).read_bytes()
        # Only look near occupied coordinates of the independent sample.
        local = set()
        for v in by_edge.values():
            while v:
                low = v & -v
                local.add(low.bit_length()-1)
                v ^= low
        valid = [(anchors[sample[j]],j) for j in local]
        for delta in offsets:
            mask = 0
            for base,j in valid:
                p = base+delta
                if 0<=p<4915136 and payload[p//8] & (128>>(p%8)):
                    mask |= 1<<j
            observed[delta].append(mask)
    predictions = defaultdict(list)
    for delta,locations in offsets.items():
        selected = sum(v << (size*i) for i,v in enumerate(observed[delta]))
        if not selected:
            continue
        for index,xy in locations:
            for dst,src in destinations[xy]:
                items = active[dst]
                if src not in items:
                    continue
                positive = (items[src]&selected).bit_count()
                negative = (items[src]&~selected).bit_count()
                if positive < 2 or positive<negative:
                    continue
                choices = tuple((v&selected).bit_count() for v in items.values())
                common = sum(choices)
                total = selected.bit_count()
                predictions[index].append((negative+total-common,negative,total,positive,common,xy,dst,src))
    result = {str(i):sorted(predictions[i])[:24] for i in range(len(points))}
    with Path("/out/experiments.json").open("x") as f:
        json.dump(result,f)
    print(json.dumps({"points":len(points),"options":len(offsets),
                      "exact":sum(any(v[0]==0 for v in items) for items in result.values()),
                      "no_proposal":sum(not r for r in result.values())}))


if __name__=="__main__":
    main()
