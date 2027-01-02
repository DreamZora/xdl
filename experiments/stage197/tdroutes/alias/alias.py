"""Inspect spelling collisions separately from the selected logical net."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import tomllib

import conductors
from frames import check
import gaps
import learn
import paths
from tiles import split, tile
from trees import edges


def wires(text):
    for net in text.split("\n\tnet ")[1:]:
        pairs = [(a.replace(".", "_", 1), b.replace(".", "_", 1)) for a, b in edges(net)]
        yield {b:a for a,b in pairs}


def mentions():
    out = {}
    for name, size in (("plans", 53), ("fit", 108), ("review", 72)):
        files = sorted(f for f in Path("/"+name).glob("*/*") if f.parts[2:] != ("yadan_blink", "default-1"))
        check(len(files) == size, "layout count")
        out[name] = files
    return out


def graph(text, groups):
    wanted = set()
    for files in groups.values():
        for src in files:
            for network in wires(src.read_text()):
                wanted.update(network)
    for network in wires(text):
        wanted.update(network)
    nodes = set()
    incoming = defaultdict(list)
    with Path("/full.dmp").open() as f:
        for line in f:
            src, colon, rest = line.partition(":")
            if colon and src.startswith("x"):
                nodes.add(src)
                for dst in rest.split():
                    if dst in wanted:
                        incoming[dst].append(src)
    check(len(nodes) == 649774, "graph")
    return nodes, incoming


def relative(wire, x, y):
    a,b,label = split(wire)
    return a-x,b-y,label


def evidence(files, nodes, incoming, *, include_edge=False):
    observations = defaultdict(Counter)
    for path in files:
        for network in wires(path.read_text()):
            for dst, src in network.items():
                x,y,name = split(dst)
                if not tile(x,y) and not (include_edge and y == 0):
                    continue
                candidate = conductors.possible(src, network, nodes, incoming[dst])
                if len(candidate) == 1:
                    observations[relative(src,x,y)][relative(candidate[0],x,y)] += 1
    return observations


def survey():
    table = tomllib.loads(Path("/before/device.toml").read_text())
    text = Path("/divider.pnl").read_text()
    profiles, locate = gaps.install()
    learn.extend(profiles)
    baseline, inventory = paths.analyze(table, text, profiles, locate, True)
    check(inventory["outcomes"]["ambiguous_code"] == 4, "original ambiguities")
    groups = mentions()
    nodes, incoming = graph(text, groups)
    aliases = {name:evidence(group, nodes, incoming) for name, group in groups.items()}
    failures = []
    for network in wires(text):
        for dst in sorted(baseline["target"].keys() & network.keys() - baseline["paths"].keys()):
            end = dst
            root = baseline["target"][dst][2]
            while end != root:
                src = network[end]
                x,y,name = split(end)
                key = relative(src,x,y)
                options = profiles.get(name,{})
                possible = conductors.possible(src,network,nodes,incoming[end])
                if end in baseline["passes"]:
                    end = src
                    continue
                if len(possible) > 1 and src not in nodes:
                    previous = paths.exits(incoming,nodes)
                    observed = conductors.at_site(x,y,name,key,previous,incoming)
                    if observed:
                        u,v,p = observed
                        candidate = f"x{x+u}y{y+v}_{p}"
                        if possible.count(candidate) == 1:
                            possible = [candidate]
                if not tile(x,y) or len(possible) != 1 or key not in options:
                    break
                matches = [k for k, v in options.items() if v == options[key]]
                if len(matches) > 1:
                    data = {}
                    for k in matches:
                        a,b,p = k
                        here = f"x{x+a}y{y+b}_{p}"
                        data[str(k)] = dict(direct=here in nodes, records={
                            g:dict(candidate=conductors.at_site(x,y,name,k,items,incoming),
                                   observed=list(items[k].items())) for g,items in aliases.items()})
                    failures.append(dict(dst=dst, end=end, src=src, possible=possible, options=data,
                                         incoming=incoming[end], width=len(options[key])))
                end = possible[0]
    with Path("/private/details.json").open("x") as out:
        json.dump(failures,out,indent=2)
    print(json.dumps(dict(ambiguous=len({f["dst"] for f in failures}), stops=len(failures),
                          unique=len({f["end"] for f in failures})), indent=2))


if __name__ == "__main__":
    survey()
