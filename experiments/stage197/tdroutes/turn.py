"""Isolate the two turns with a real adjacent input instead of truncating a path."""
from collections import Counter
from dataclasses import replace
from pathlib import Path
import re

from frames import check, Difference
from readback import reject
import graph
import pins
import same
import transfer


def inventory():
    for group, variant, outputs in (("turn",1,[10]), ("outputs",1,[11,12,13]),
                                    ("neighbor",0,[10,11,12,13]), ("distant",1,[14,16,17,18])):
        for output in outputs:
            parent = Path("/")/group
            if group != "turn":
                parent /= str(output)
            yield variant, output, parent, (("3425","4523") if variant else ("3452","4532"))


def samples(pads, fabric):
    nodes, rows = fabric
    wanted = set()
    for _, _, folder, orders in inventory():
        for order in orders:
            text = (folder/order/"0962/td/design.pnl").read_text()
            wanted.update(s.replace(".","_",1) for s in re.findall(r"^\s*x[^,\s]+,([^;\s]+);$", text, re.M))
    with Path("/full.dmp").open() as handle:
        for line in handle:
            name, _, adjacent = line.partition(":")
            if name in wanted and name in nodes:
                rows[name] = tuple(adjacent.split())
    chosen = None
    outcomes = []
    for variant, output, folder, orders in inventory():
        accepted = {}
        failed = Counter()
        for order in orders:
            cases = []
            for table in ("0962", "F69D"):
                root = folder / order / table
                count, = re.findall(r"Init pips completely, net num: 6, pip num: (\d+)",
                                    (root/"td.log").read_text(errors="replace"))
                try:
                    cases.append(pins.observe(root,order,int(table,16),pads,fabric,pip_count=int(count),
                                              pair_count=int(count)+13,site=("1","57",str(variant)),
                                              output=str(output)))
                except Difference as err:
                    check(str(err) == "directed hop", "unexpected placement or report failure")
                    failed[str(err)] += 1
            if len(cases) == 2:
                a,b = cases
                check(a.pinned == b.pinned and a.sdf == b.sdf and a.routes == b.routes, "changed route")
                check(len(pins.changes(a.data,b.data)) == 16, "complement")
                accepted[order] = cases
        outcomes.append(dict(site=variant, output=output, matched_pairs=len(accepted), rejected=dict(failed)))
        if chosen is None and len(accepted) == 2:
            chosen = output,folder,accepted
    check(chosen is not None, "no usable output")
    return chosen, outcomes


def alternate(train, case, fabric):
    nodes, rows = fabric
    old = case.routes["c"]
    check(len(old) == 5, "unexpected input depth")
    prefix, endpoint = old[:2],old[3][1]
    known = set()
    for other in train.values():
        for pin in "abcd":
            route = other.routes[pin]
            if route[:2] == prefix:
                known.add((route[2],route[3][0]))
    check(len(known) == 2, "missing turn")
    alternate, = [(segment,exit_name) for segment,exit_name in known if segment != old[2]]
    edge, alias = alternate
    check(alias.partition("_")[0] == endpoint.partition("_")[0], "unknown exit")
    new = prefix + (edge,(alias,endpoint),old[-1])
    graph.trace(new, rows, nodes)
    other = {dst for pin,route in case.routes.items() if pin != "c" for _,dst in route}
    check(not any(dst in other for _,dst in new), "short")
    # The endpoint is not a source of the candidate segment.
    check(rows[endpoint].count(edge[1]) == 0, "reverse exists")
    removed = dict(rows)
    removed[edge[1]] = tuple(w for w in rows[edge[1]] if w != endpoint)
    reject("directed hop",graph.trace,new,removed,nodes)
    return new


def route_text(path):
    return "\n".join("\t\t\t"+a.replace("_",".",1)+","+b.replace("_",".",1)+";" for a,b in path)


def collect(train, pads, fabric, out, source=None, verify=None):
    (output,folder,cases), inventory_report = samples(pads, fabric)
    labels = {}
    for order, pair in cases.items():
        for table, case in zip(("0962","F69D"), pair, strict=True):
            root = folder/order/table
            old = (root/"td/design.pnl").read_text()
            i,j = same.route_span(old,"c")
            check(old[i:j] == route_text(case.routes["c"]), "original route")
            new = alternate(train, case, fabric)
            for scenario in ("change","restore"):
                label = scenario+order+table
                text = old if scenario=="restore" else old[:i]+route_text(new)+old[j:]
                if out:
                    with (out/(label+".pnl")).open("x") as f:
                        f.write(text)
                    with (out/(label+".adc")).open("x") as f:
                        f.write((root/"truth.adc").read_text())
                else:
                    image = verify(label, text, source)
                    if scenario=="restore":
                        check(image == case.data,"restore")
                    else:
                        labels[order+table] = case, replace(case,routes=dict(case.routes,c=new),data=image)
    return dict(output=output, inventory=inventory_report), labels


def discriminate(train, pads, fabric, fields, verify):
    summary, pairs = collect(train,pads,fabric,None,Path("/turns"),verify)
    ambiguous = {bit:candidates.copy() for bit,candidates in fields.items() if len(candidates)>1}
    check(len(ambiguous) == 8, "original pairs")
    steps = summary["pairs"] = {}
    reference = None
    for label,(normal, other) in pairs.items():
        changes = pins.changes(normal.data,other.data)
        if reference is None:
            reference = changes
        check(changes == reference, "route change depends on unrelated input")
        first = not steps
        count = 0
        missing = 0
        for trial in (normal, other):
            wrong, unknown = transfer.reject(ambiguous, trial)
            missing += len(unknown)
            if first:
                for bit,dst in wrong:
                    del ambiguous[bit][dst]
                    count += 1
            else:
                check(not wrong, "new contradiction")
        steps[label] = dict(changes=len(changes),outside=len(changes-fields.keys()),
                            rejected=count,unknown=missing)
    summary["survivors"] = dict(Counter(map(len,ambiguous.values())))
    check(all(ambiguous.values()),"lost all explanations")
    fields.update(ambiguous)
    return summary
