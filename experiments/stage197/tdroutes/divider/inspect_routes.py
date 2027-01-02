"""Read physical adjacency and pin assignments; no archived routing images."""
from collections import defaultdict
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


def key(a, b):
    x,y,name = split(b)
    sx,sy,label = split(a)
    return name,(sx-x,sy-y,label)


def nets(text):
    for net in text.split("\n\tnet ")[1:]:
        yield net.splitlines()[0].strip(), [(a.replace(".","_",1), b.replace(".","_",1))
                                         for a,b in edges(net)]


def inventory():
    profiles, locate = gaps.install()
    learn.extend(profiles)
    table = tomllib.loads(Path("/before/device.toml").read_text())
    text = Path("/divider.pnl").read_text()
    model, counts = paths.analyze(table, text, profiles, locate, True)
    check(len(model["paths"]) == 73, "scope")
    pending = set(model["target"]) - model["paths"].keys()
    needed = {b for _,packet in nets(text) for _,b in packet}
    incoming = defaultdict(list)
    nodes = set()
    with Path("/full.dmp").open() as fp:
        for line in fp:
            src, sep, rest = line.partition(":")
            if sep and src.startswith("x"):
                nodes.add(src)
                for b in rest.split():
                    if b in needed:
                        incoming[b].append(src)
    records = []
    wanted = set()
    for name, packet in nets(text):
        prior = {b:a for a,b in packet}
        for end in sorted(pending & prior.keys()):
            root = model["target"][end][2]
            trail = []
            cur = end
            while cur != root:
                a = prior[cur]
                label, code = key(a, cur)
                xyz = split(cur)
                if cur in model["passes"]:
                    reason = "pass"
                elif not tile(*xyz[:2]):
                    reason = "outside"
                elif label not in profiles:
                    reason = "no_field"
                elif code not in profiles[label]:
                    reason = "missing"
                elif list(profiles[label].values()).count(profiles[label][code]) != 1:
                    reason = "ambiguous"
                else:
                    reason = "known"
                options = conductors.possible(a, prior, nodes, incoming[cur])
                if reason == "pass":
                    options = [a]
                trail.append([a,cur,reason,options])
                if len(options) != 1:
                    break
                cur = options[0]
            issues = [item for item in trail if item[2] not in ("pass", "known")]
            if issues and issues[0][2] == "missing":
                records.append((name,end,trail))
                wanted.update(key(a,b) for a,b,reason,_ in issues if reason == "missing")
    check(len(records) == 6, "missing input count")
    observations = defaultdict(list)
    for case in json.loads(Path("/cases.json").read_text()):
        for name, packet in nets(Path("/history", case).read_text()):
            for a,b in packet:
                addr = key(a,b)
                if addr in wanted and tile(*split(b)[:2]):
                    observations[addr].append([case,name,a,b])
    rows = []
    detail = []
    for k in sorted(wanted):
        items = observations[k]
        target = {b for _,_,trail in records for a,b,reason,_ in trail if key(a,b) == k}
        others = [x for x in items if x[-1] not in target]
        rows.append(dict(contacts=len(items), off_site=len(others), width=len(next(iter(profiles[k[0]].values()))),
                         sites=len({x[-1] for x in others}), files=len({x[0] for x in others})))
        detail.append([k, sorted(target), others])
    with Path("/out/routes.json").open("x") as f:
        json.dump(dict(records=records, observations=detail),f)
    return dict(missing=len(records), cases=len(wanted), old=counts["outcomes"], available=rows)


if __name__ == "__main__":
    print(json.dumps(inventory(), indent=2))
