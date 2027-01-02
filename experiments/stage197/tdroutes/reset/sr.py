"""Measure reset paths using the frozen selector rows, without mounting the target image."""
from collections import Counter, defaultdict
from pathlib import Path
import json
import re
import sys
import tomllib

import conductors
import feedback
import gaps
import learn
import paths
from frames import check
from tiles import split, tile
from trees import edges

RELEASE = "xumi$sys$release"
ORIGINS = {"key_n_dup_1":"key_n", RELEASE+"[1]":"release"}


def inventory(wanted):
    for plan in Path("/plans").glob("*/*"):
        wanted.update(b.replace(".", "_", 1) for _, b in edges(plan.read_text()))
    incoming = defaultdict(list)
    nodes = set()
    with Path("/full.dmp").open() as stream:
        for line in stream:
            src, sep, tail = line.partition(":")
            if src.startswith("x") and sep:
                nodes.add(src)
                for dst in tail.split():
                    if dst in wanted:
                        incoming[dst].append(src)
    check(len(nodes) == 649774, "graph size")
    return nodes, incoming, paths.exits(incoming, nodes)


def resources(text):
    cells = feedback.netlist(text)
    _, records = feedback.states(cells, "count", RELEASE)
    users = defaultdict(set)
    for name, (cell, lane, _) in records.items():
        source = "key_n" if name.startswith(RELEASE) else "release"
        x, y, z = cell.xyz
        users[source, f"x{x}y{y}_sr{z}"].add(f"x{x}y{y}z{z}q{lane}")
    check(len(users) == 14 and sum(map(len, users.values())) == 26, "SR users")
    return users


def topology(text, profiles):
    wanted = set()
    trees = {}
    users = resources(text)
    for block in text.split("\n\tnet ")[1:]:
        name = block.splitlines()[0].strip()
        if name not in ORIGINS:
            continue
        source = ORIGINS[name]
        wires = [(a.replace(".", "_", 1), b.replace(".", "_", 1)) for a, b in edges(block)]
        raw = {b:a for a,b in wires}
        check(len(raw) == len(wires), "repeated destination")
        roots = [b for a, b in wires if "_slice[" in a or "_pad[" in a]
        root, = roots
        destinations = set()
        for a, b in wires:
            if b.endswith(".sr"):
                x, y, z = re.fullmatch(r"x(\d+)y(\d+)_slice\[([0-3])\].sr", b).groups()
                check(a == f"x{x}y{y}_sr{z}", "SR lane")
                destinations.add(a)
        check(destinations == {dst for key, dst in users if key == source}, "SR terminal set")
        wanted.update(raw)
        trees[source] = root, raw, destinations
    check(set(trees) == set(ORIGINS.values()), "SR trees")
    nodes, incoming, exits = inventory(wanted)
    detail = {}
    traces = {}
    for source, (root, raw, destinations) in trees.items():
        seen = set(raw)
        for dst in sorted(destinations):
            trail = []
            point = dst
            while point != root:
                check(point in raw and point not in trail, "route cycle or missing predecessor")
                src = raw[point]
                x, y, name = split(point)
                a, b, local = split(src)
                key = a-x, b-y, local
                options = profiles.get(name, {})
                possible = conductors.possible(src, seen, nodes, incoming[point])
                if len(possible) > 1 and src not in nodes:
                    observed = conductors.at_site(x,y,name,key,exits,incoming)
                    if observed:
                        u,v,label = observed
                        candidate = f"x{x+u}y{y+v}_{label}"
                        if possible.count(candidate) == 1:
                            possible = [candidate]
                if len(possible) != 1:
                    reason = "connection"
                elif not tile(x,y):
                    reason = "outside"
                elif key not in options:
                    reason = "key" if options else "field"
                elif sum(code == options[key] for code in options.values()) != 1:
                    reason = "ambiguous"
                elif not any(options[key].values()):
                    reason = "zero"
                else:
                    reason = "known"
                detail[point] = dict(key=key, possible=possible, reason=reason, source=src)
                trail.append(point)
                if len(possible) != 1:
                    break
                point = possible[0]
            traces[dst] = trail
    return detail, traces, incoming, exits


def inspect(output):
    profiles, locate = gaps.install()
    learn.extend(profiles)
    text = Path("/divider.pnl").read_text()
    detail, trails, _, _ = topology(text, profiles)
    with Path("/out/notes.json").open("x") as f:
        json.dump(dict(detail=detail, trails=trails), f)
    output.update(sinks=len(trails), distinct=Counter(d["reason"] for d in detail.values()),
                  complete=sum(all(detail[d]["reason"]=="known" for d in trail) for trail in trails.values()))


if __name__ == "__main__":
    result = {}
    try:
        if sys.argv[1] == "inspect":
            inspect(result)
        elif sys.argv[1] == "read":
            import compare
            compare.audit(result)
        elif sys.argv[1] == "plan":
            import route
            route.make(result)
        else:
            import corner
            corner.measure(result)
    finally:
        print(json.dumps(result, indent=2))
