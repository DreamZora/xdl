"""Bind the register polarity and half-block code without mounting the target transfer."""
from collections import Counter
import json
from pathlib import Path
import re

from frames import check
from survey import census, target, kind, metadata
from trees import endpoints, connect, edges


def entry(source, writes, codes):
    positions = [p for p,v in writes]
    wanted = [v for p,v in writes]
    check(positions and len(set(positions))==len(writes) and codes.count(wanted)==1, "ambiguous source")
    check(all(len(code)==len(writes) and set(code) <= {0,1} for code in codes), "code shape")
    return dict(src=source, positions=positions, codes=codes, writes=writes)


def validate(links):
    known = {}
    for dest,row in links.items():
        if row.get("fixed"):
            check(not row.get("writes"), "fixed with settings")
            continue
        check(row["positions"]==[p for p,v in row["writes"]], "wrong ordering")
        entry(row["src"],row["writes"],row["codes"])
        for p,value in row["writes"]:
            check(p not in known, "repeated bit")
            known[p] = value
    return known


def main():
    data = json.loads(Path("/halves.json").read_bytes())
    source = target()
    _, observed, graph = census(source)
    rows, terminals, nets = endpoints(Path("/target.pnl").read_text(), True)
    tree = connect(rows, terminals)
    links = {}
    kinds = Counter()
    business = set()
    for name,net in nets.items():
        if name == "clk_dup_1":
            continue
        for a,b in edges(net):
            business.update(k.replace(".","_",1) for k in (a,b))
    relays = [k for k in business if re.fullmatch(r"x\d+y\d+_clk[01]",k)]
    check(not business & (set(source)|set(source.values())), "clock/data reuse")
    for pin,path in tree.items():
        if ".slice[" not in pin:
            continue
        dst = path[-2].replace(".","_",1)
        half = path[-3].replace(".","_",1)
        tap = path[-4].replace(".","_",1)
        check(graph[dst]==[half] and observed[dst].keys()=={half}, "last link")
        check(graph[half].count(tap)==1 and observed[half].keys()=={tap}, "tap predecessor")
        check((set(graph[half]) & source.keys())=={tap}, "competing clock source")
        p,zero = data["polarities"][dst]
        links[dst] = dict(entry(half, [[p,zero]], [[0],[1]]), polarity=terminals[pin])
        kinds["polarity"] += 1
        role = int(half[-1])
        if half in links:
            continue
        kinds["ML"[role]] += 1
        book = data["books"][role]
        anchor = data["settings"][half]["base"]
        writes = [[anchor+p,v] for p,v in zip(book["offsets"],book["target"],strict=True)]
        links[half] = entry(tap,writes,book["codes"])
    check(kinds==dict(polarity=46,M=15,L=16), "branch inventory")
    active = validate(links)
    print(json.dumps(dict(groups=kinds,links=len(links),bits=len(active),high=sum(active.values()),
                          ordinary_clock_relays=len(relays),shared_electrodes=0)))
    with Path("/out/links.json").open("x") as out:
        json.dump(dict(links=links),out)


if __name__ == "__main__":
    main()
