"""Census clock connectivity and prior observations, without reading the target payload."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from frames import check
from trees import endpoints, connect, track, edges


def parsed(text):
    rows, terminals, nets = endpoints(text, True)
    paths = connect(rows, terminals)
    check(len(rows) == len(set(rows)), "duplicate clock edges")
    check(all(track(path) == "3" for path in paths.values()), "unexpected clock track")
    root = "x14y0.inck_2"
    return paths, {(a.replace(".", "_",1), b.replace(".", "_",1)) for a,b in rows
                   if b not in terminals}


def target():
    text = Path("/target.pnl").read_text()
    paths, active = parsed(text)
    source = {b:a for a,b in active}
    check(len(paths) == 47 and len(source) == len(active) == 112, "clock scope")
    ledger = json.loads(Path("/ledger.json").read_bytes())["rows"]
    clk = [r for r in ledger if r["group"] == "clock"]
    others = {(s["src"],s["dst"]) for r in ledger if r["group"] != "clock" for s in r["steps"]}
    check(len(clk)==47 and set(source).isdisjoint(dst for src,dst in others), "shared destination")
    lookup = {p[-2].replace(".","_",1):p for p in paths.values()}
    for row in clk:
        trail = [v.replace(".","_",1) for v in reversed(lookup[row["sink"]][:-1])]
        check(len(trail)==11 and row["polarity"]=="CLK" and row["root"]=="x14y0_inck_2", "clock binding")
        check(trail == [s["dst"] for s in row["steps"]] and all(source[s["dst"]] == s["src"]
              and s["owner"] == "clock" for s in row["steps"]), "branch continuity")
    return source


def metadata(key):
    return key.split("_",1)[1]


def kind(key):
    return re.sub(r"\d+", "", metadata(key))


def census(source):
    options = defaultdict(Counter)
    layouts = {}
    for file in sorted(Path("/history").glob("*/*")):
        _, rows = parsed(file.read_text())
        key = file.parent.name+"/"+file.name
        layouts[key] = {dst for src,dst in rows if source.get(dst)==src}
        for src,dst in rows:
            if dst in source:
                options[dst][src] += 1
    check(len(layouts)==233 and "yadan_monitor/timing-23" not in layouts, "training")
    incoming = defaultdict(list)
    with Path("/full.dmp").open() as fp:
        for line in fp:
            src, sep, tail = line.partition(":")
            if sep:
                for dst in tail.split():
                    if dst in source:
                        incoming[dst].append(src)
    return layouts, options, incoming


def main():
    source = target()
    layouts, observations, graph = census(source)
    count = defaultdict(Counter)
    for dst,src in source.items():
        row = count[kind(dst)]
        row["expected"] += 1
        row["seen"] += int(observations[dst][src]>0)
        row["multiple_sources"] += int(len(observations[dst])>1)
        row["graph"] += int(src in graph[dst])
        row["one_incoming"] += int(graph[dst] == [src])
        row["parallel"] += int(graph[dst].count(src)>1)
        row["competing"] += int(len(set(graph[dst]) & source.keys())>1)
    ranks = sorted(((len(points),name) for name,points in layouts.items()),reverse=True)
    print(json.dumps(dict(census=count, best=ranks[:6]),indent=2))


if __name__ == "__main__":
    main()
