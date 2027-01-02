"""A frozen, image-free handoff of all real terminals, including every downstream gap."""
from collections import Counter, defaultdict
import json
from pathlib import Path

from frames import check
from trees import endpoints, connect, edges
from tiles import split,tile
from combine import relative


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
        elif any(r["kind"]=="pad" and dst==r["sink"] for r,_ in visits) or kind=="parallel":
            owner = "pad"
        elif kind=="outside":
            owner = "boundary"
        elif row["group"]=="ground" or any(r["kind"] in ("reset","enable","pad") for r,_ in visits):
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


def follow_parallel(steps, sink, root, text, evidence):
    """Resume an interrupted trace only when all physical copies have the same origin."""
    profiles,locate,graph,proofs,boundary = evidence
    network, = [n for n in text.split("\n\tnet ")[1:] if ","+sink.replace("_",".")+";" in n]
    incoming = {label(d):label(s) for s,d in edges(network)}
    dst = steps.pop()["dst"]
    while dst != root:
        check(dst not in {s["dst"] for s in steps}, "branch cycle")
        alias = incoming[dst]
        options = [v for v in graph[dst] if v in incoming and (alias not in graph[dst] or v==alias)]
        if len(set(options)) != 1:
            steps.append(entry(dst,None,alias,"no_unique_arc"))
            return
        src = options[0]
        x,y,name,key = relative(alias,dst)
        codes = profiles.get(name,{})
        if len(options)>1:
            status = "parallel"
        elif not tile(x,y):
            status = "outside"
        elif not codes:
            status = "missing_field"
        elif key not in codes:
            status = "unknown_source"
        elif not any(codes[key].values()):
            status = "zero_code"
        elif list(codes.values()).count(codes[key])>1:
            status = "equivalent" if dst in proofs else "ambiguous_code"
        else:
            status = "confirmed"
        steps.append(entry(dst,src,alias,status))
        dst = src


def build(text, traces, targets, proofs, covered, evidence=None):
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
            if evidence:
                root = sink.split("_")[0]+"_hard_gnd"
                check(evidence[2][sink].count(root)==1,"physical ground")
                steps[0]["src"] = root
        else:
            steps = [entry(dst,src,alias,"equivalent" if dst in proofs else status)
                     for dst,(src,alias,status) in traces[sink].items()]
            if evidence and steps[-1]["src"] is None:
                follow_parallel(steps,sink,root,text,evidence)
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


def export(report,text,traces,targets,proofs,covered,evidence):
    rows,totals = build(text,traces,targets,proofs,covered,evidence)
    report["inventory"] = dict(rows=len(rows), complete=len(covered), open=len(rows)-len(covered),
                               distinct=totals)
    with Path("/out/ledger.json").open("x") as stream:
        json.dump(dict(schema=1, target="yadan_monitor/timing-23",rows=rows),stream,indent=2)
    return rows
