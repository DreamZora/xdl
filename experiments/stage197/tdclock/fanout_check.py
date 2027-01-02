"""Build a single shared tree from the incidence of observed switching groups."""
from collections import defaultdict
from itertools import combinations
import json
from pathlib import Path
import re
import sys

from frames import check
from mesh import declaration, responses, switch


def compile_graph(local):
    idle, taps, groups = {}, {}, defaultdict(list)
    nodes = {}
    wires = ["root"]
    resources = ["ref"]
    sites = ['{name="clock",mode="ref",x=14,y=0,resources=["ref"],pad="34",pins={p="root"}}']
    links = []
    for r, pattern in ((0, 4), (3, 7)):
        destinations = defaultdict(set)
        for tile, fields in local.items():
            for p, level in fields[pattern]:
                value = level ^ int(r == 0)
                check(idle.setdefault(p, value) == value, "opposed trunk")
                destinations[p].add(tile)
        for p, tiles in destinations.items():
            groups[r, frozenset(tiles)].append((p, 1-idle[p]))
    check(len(idle) == sum(map(len, groups.values())), "rail alias")
    for (r, area), values in sorted(groups.items(), key=lambda item: (-len(item[0][1]), sorted(item[0][1]), item[0][0])):
        for rail, peer in nodes:
            if r == rail:
                check(not (area & peer) or area < peer, "non-nested sharing")
        parent = min((peer for rail, peer in nodes if rail == r and area < peer), key=len, default=None)
        wire = "branch"+str(len(nodes))
        nodes[r, area] = wire
        wires.append(wire)
        links.append(switch(wire, nodes[r, parent] if parent else "root", wire, values))

    for tile, fields in local.items():
        x, y = map(int, re.fullmatch(r"x(\d+)y(\d+)", tile).groups())
        for i, role in enumerate("ml"):
            label = tile+role
            clk, d, q = label+"_clk", label+"_d", label+"_q"
            wires.extend([clk, d, q])
            resources.extend([label, d, q])
            sites.append(f'{{name="{label}",mode="store",x={x},y={y},resources=["{label}"],'
                         f'pins={{pulse="{clk}",data="{d}",stored="{q}"}}}}')
            for wire, mode in ((d, "entry"), (q, "exit")):
                sites.append(f'{{name="{wire}",mode="{mode}",x={x},y={y},resources=["{wire}"],'
                             f'pad="{wire}",pins={{p="{wire}"}}}}')
            for p, _ in fields[5+i]:
                check(p not in taps and p not in idle, "leaf alias")
                taps[p] = label
            for r in (0, 3):
                subset = min((area for rail, area in nodes if rail == r and tile in area), key=len)
                levels = [(p, v ^ int(r == 3)) for p, v in fields[5+i]]
                links.append(switch(label+str(r), nodes[r, subset], clk, levels))

    recipe = Path("/window.toml").read_text().split("[recipe]\n")[1].split("[modes.read]")[0]
    with Path("/model/device.toml").open("x") as f:
        f.write(declaration([p for p, v in idle.items() if v], wires, resources, sites, links, recipe))
    return dict(tiles=len(local), leaf_bits=len(taps), trunk_bits=len(idle), groups=len(groups),
                switches=len(links), wires=len(wires), sites=len(sites))


def calibrate():
    samples = json.loads(Path("/pairs.json").read_bytes())
    local = {tile: responses(tile, pair) for tile, pair in samples.items()}
    counts = {}
    for a, b in combinations(local, 2):
        counts[a+"-"+b] = [len(set(local[a][n]) & set(local[b][n])) for n in (4, 7)]
    print(json.dumps(dict(overlap=counts, model=compile_graph(local)), indent=2))


if __name__ == "__main__":
    if sys.argv[1] == "prepare":
        calibrate()
