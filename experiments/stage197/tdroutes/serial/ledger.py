"""A frozen, image-free handoff of all real terminals, including every downstream gap."""
from collections import Counter, defaultdict
import json
from pathlib import Path

from frames import check
from trees import endpoints, connect, edges


def label(node):
    return node.replace(".", "_", 1)


def entry(dst, src, alias, status):
    return dict(dst=dst, src=src, alias=alias, status=status, owner=None)


def assignments(rows):
    used = defaultdict(list)
    for row in rows:
        for step in row["steps"]:
            used[step["dst"]].append((row,step))
    inventory = Counter()
    for dst, visits in used.items():
        row, step = visits[0]
        check(all(other==step and sibling["net"]==row["net"] for sibling,other in visits), "shared network")
        kind = step["status"]
        if kind in ("confirmed","pass","equivalent"):
            continue
        if row["kind"]=="clock":
            owner = "clock"
        elif any(r["kind"]=="pad" and dst==r["sink"] for r,_ in visits):
            owner = "pad"
        elif kind=="outside":
            owner = "boundary"
        elif row["group"]=="ground" or any(r["kind"] in ("reset","enable") for r,_ in visits):
            owner = "control"
        elif kind=="missing_field":
            owner = "boundary"
        elif kind=="unknown_source":
            owner = "ordinary"
        else:
            owner = "union"
        for _, item in visits:
            item["owner"] = owner
        inventory[owner]+=1
    return inventory


def build(text, traces, targets, proofs, covered):
    links, terminals, _ = endpoints(text,True)
    paths = connect(links,terminals)
    raw = {}
    for net in text.split("\n\tnet ")[1:]:
        for src, dst in edges(net):
            if ".pad[" in dst or ".slice[" in dst:
                check(label(src) not in raw, "duplicate terminal")
                raw[label(src)] = (net.splitlines()[0].strip(),dst)
    rows = []
    for sink,(group,kind,root,_) in targets.items():
        net,pin = raw[sink]
        if group=="ground":
            root = sink.split("_")[0]+"_gnd"
            steps = [entry(sink,root,root,"constant")]
        else:
            steps = [entry(dst,src,alias,"equivalent" if dst in proofs else status)
                     for dst,(src,alias,status) in traces[sink].items()]
        rows.append(dict(id=label(pin),net=net,root=root,sink=sink,group=group,kind=kind,
                         complete=sink in covered,steps=steps))
    for pin, chain in paths.items():
        root = label("x14y0.inck_2")
        chain = [root,*map(label,chain[:-1])]
        steps = [entry(dst,src,src,"clock") for dst,src in zip(chain[:0:-1],chain[-2::-1],strict=True)]
        net,actual = raw[chain[-1]]
        check(actual==pin,"clock receiver")
        rows.append(dict(id=label(pin),net=net,root=root,sink=chain[-1],group="clock",kind="clock",
                         complete=False,polarity=terminals[pin],steps=steps))
    check(len(raw)==len(rows)==len({r["id"] for r in rows})==460 and len(paths)==47,"terminal ledger")
    totals = assignments(rows)
    for row in rows:
        wire = row["sink"]
        for step in row["steps"]:
            check(step["dst"]==wire,"gap in chain")
            wire = step["src"]
        check(wire==row["root"] or wire is None,"wrong end")
        check(row["complete"] == all(not s["owner"] for s in row["steps"]),"incomplete route")
    return rows,totals


def export(report,text,traces,targets,proofs,covered):
    rows,totals = build(text,traces,targets,proofs,covered)
    report["inventory"] = dict(rows=len(rows), complete=len(covered), open=len(rows)-len(covered),
                               distinct=totals)
    with Path("/out/ledger.json").open("x") as stream:
        json.dump(dict(schema=1, target="yadan_monitor/timing-23",rows=rows),stream,indent=2)
