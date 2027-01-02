"""Choose one bounded replacement with a verified code at every conductor."""
from collections import Counter, defaultdict
from copy import deepcopy
import json
from pathlib import Path
import re
import sys
import tomllib

import conductors
from frames import check, parse
from model import toml
from pins import at, changes
from projection import frames
from readback import reject
from tiles import split
from trees import edges


def inventory():
    nodes = set()
    tiles = defaultdict(list)
    with Path("/full.dmp").open() as graph:
        for line in graph:
            src, sep, values = line.partition(":")
            if not sep or not src.startswith("x"):
                continue
            nodes.add(src)
            for dst in values.split():
                if re.match(r"x[1-7]y[1-7]_", dst):
                    tiles[dst].append(src)
    # The same 54 calibrations as the initial network. A plan can teach an
    # exit spelling but not supply an otherwise unknown selector value.
    learned = defaultdict(set)
    for sample in sorted(Path("/plans").glob("*/*")):
        for net in sample.read_text().split("\n\tnet ")[1:]:
            pairs = [(a.replace(".","_",1), b.replace(".","_",1)) for a,b in edges(net)]
            seen = {b for a,b in pairs}
            for alias, dst in pairs:
                if dst not in tiles or alias in nodes:
                    continue
                possible = conductors.possible(alias, seen, nodes, tiles[dst])
                if len(possible) == 1:
                    sx, sy, label = split(alias)
                    x, y, _ = split(dst)
                    u, v, name = split(possible[0])
                    learned[sx-x, sy-y, label].add((u-x, v-y, name))
    return tiles, learned


def discover(plan, profiles, locate, text, prior, stats):
    from decode import explain
    incoming, exits = inventory()
    occupied = {b.replace(".","_",1) for _,b in edges(text)}
    endpoints = plan["paths"].keys() - prior["paths"].keys()
    used = Counter(node for path in plan["paths"].values() for node in path)
    reserved = {p for _,data in plan["active"].values() for p in data}
    table = tomllib.loads(Path("/union.toml").read_text())
    reserved.update(w["bit"] for r in table["sites"] + table["switches"] for w in r.get("writes",[]))
    reserved.update(table["modes"]["ten"]["nodes"][0]["offsets"])
    check(len(reserved)==3409 and len(endpoints)==15, "changed graph")
    candidates = defaultdict(list)
    wires = set()
    for dst in incoming:
        x,y,name = split(dst)
        if dst not in endpoints and (dst in occupied or not re.fullmatch(r"[nesw][12]beg\d+",name)):
            continue
        base = locate(f"x{x}y{y}z0")[0]
        for key, code in profiles.get(name,{}).items():
            if not any(code.values()):
                continue
            dx,dy,label = key
            alias = f"x{x+dx}y{y+dy}_{label}"
            if alias in plan["signals"]:
                src = alias
            else:
                matched = conductors.at_site(x,y,name,key,exits,incoming)
                if not matched:
                    continue
                u,v,pin = matched
                src = f"x{x+u}y{y+v}_{pin}"
            if dst == src or (src in occupied and src not in plan["signals"]):
                continue
            fields = {base+p:v for p,v in code.items()}
            if dst in endpoints:
                options = plan["choices"][dst]
                if src in options or fields in options.values() or fields.keys()!=plan["active"][dst][1].keys():
                    continue
            elif not reserved.isdisjoint(fields):
                continue
            if explain(dst,src,fields,profiles,locate,incoming,{},{}) != "confirmed":
                continue
            check((src,dst) not in wires, "parallel alternate")
            wires.add((src,dst))
            candidates[src].append((dst,alias,fields))
    found = []
    for receiver in sorted(endpoints):
        old = plan["paths"][receiver]
        if any(used[n] != 1 or n in plan["passes"] for n in old):
            continue
        root = plan["target"][receiver][2]
        frontier = [([root], [])]
        for _ in range(4):
            next_level = []
            for trail, codes in frontier:
                for dst,alias,fields in candidates[trail[-1]]:
                    if dst in trail or any(not fields.keys().isdisjoint(c) for _,c in codes):
                        continue
                    path = [*trail,dst]
                    steps = [*codes,(alias,fields)]
                    if dst == receiver:
                        found.append((len(steps),path,steps))
                    elif dst not in endpoints:
                        next_level.append((path,steps))
            frontier = next_level
    stats.update(terminal_count=len(endpoints), eligible_arcs=len(wires), alternatives=len(found),
                 by_length=Counter(k for k,*_ in found))
    check(found, "no complete alternative")
    return min(found), incoming


def edit(text, path, steps, traces):
    def line(alias, dst):
        return "\t\t\t" + (alias+","+dst+";").replace("_",".")
    before = list(reversed(traces[path[-1]].items()))
    old = "\n".join(line(alias,dst) for dst,(_,alias,_) in before)
    new = "\n".join(line(alias,dst) for dst,(alias,_) in zip(path[1:],steps,strict=True))
    check(text.count(old)==1, "ambiguous change")
    return text.replace(old,new)


def prepare(plan, path, steps, edited):
    table = tomllib.loads(Path("/union.toml").read_text())
    new = path[1:-1]
    check(not set(new).intersection(table["wires"]), "already occupied")
    table["wires"].extend(new)
    table["revision"] = "union-detour"
    sink = path[-1]
    old, = [s["name"] for s in table["switches"] if s["to"] == sink]
    for i,(src,dst,(_,word)) in enumerate(zip(path[:-1],path[1:],steps,strict=True)):
        name = "hop_detour_"+str(i)
        table["switches"].append({"name":name, "from":plan["signals"].get(src,src), "to":dst,
            "writes":[dict(bit=p,value=bool(v)) for p,v in sorted(word.items())]})
    with Path("/out/device.toml").open("x") as stream:
        for key,value in table.items():
            print(key+"="+toml(value),file=stream)
    for label,names in dict(switch=[old],blocked=[old,name]).items():
        board = json.loads(Path("/board.json").read_bytes())
        board.setdefault("disabled_switches",[]).extend(names)
        with Path("/out",label+".json").open("x") as stream:
            json.dump(board,stream)
    with Path("/out/switch.pnl").open("x") as stream:
        stream.write(edited)
    with Path("/out/switch.adc").open("xb") as stream:
        stream.write(Path("/reference/base.adc").read_bytes())


def assignment(folder):
    layout = json.loads((folder/"layout.json").read_bytes())
    graph = json.loads((folder/"report.json").read_bytes())["device_bindings"]
    names = {(s["from"],s["index"]):s["name"] for s in graph["switches"]}
    used = [(net,names[tuple(edge)]) for net,seq in layout["routes"].items() for edge in seq]
    check(len(used) == len(set(used)), "duplicate routing record")
    return layout["sites"], set(used)


def compare(report, plan, evidence, path, steps, edited, incoming):
    import feedback
    import logic
    import routes
    from decode import decode
    from fanout import flip
    from union_check import REVISION, arcs, positions, vendor

    output = Path("/production")
    check((output/"revision.txt").read_text().strip() == REVISION and
          (Path("/original/revision.txt").read_text().strip() == REVISION), "producer revision")
    check(json.loads((output/"status.json").read_bytes()) ==
          dict(base="delivered", switch="delivered", blocked="E_IMPLEMENT", restore="delivered"),
          "reroute status")
    table = tomllib.loads(Path("/union.toml").read_text())
    sink = path[-1]
    earlier = plan["paths"][sink]
    alternate = list(reversed(path[1:]))
    graph = arcs(table)
    choices = deepcopy(plan["choices"])
    old = {p:v for dst in earlier for p,v in plan["active"][dst][1].items()}
    new = {p:v for _,word in steps for p,v in word.items()}
    for src, dst, (_,word) in zip(path[:-1],path[1:],steps,strict=True):
        choices.setdefault(dst,{})[src] = word
        graph.setdefault(dst,{})[plan["signals"].get(src,src)] = word
    profiles, locate, links, proofs, boundary = evidence
    evidence = profiles, locate, links | incoming, proofs, boundary
    footprint = positions(table) | {p for _,word in plan["active"].values() for p in word} | new.keys()
    expected_delta = {p for p in old.keys() | new.keys() if old.get(p,0) != new.get(p,0)}

    def read(image):
        fields = plan["active"][sink][1]
        seen = {p:at(image,p) for p in fields}
        drivers = [src for src, word in choices[sink].items() if seen == word]
        check(len(drivers) == 1, "unknown terminal source")
        switched = drivers[0] == path[-2]
        trace = deepcopy(plan)
        trace["choices"] = choices
        if switched:
            trace["paths"][sink] = alternate
            for dst in earlier:
                del trace["active"][dst]
            for src, dst, (_,word) in zip(path[:-1],path[1:],steps,strict=True):
                trace["active"][dst] = src,word
        unused = old.keys()-new.keys() if switched else new.keys()-old.keys()
        check(not any(at(image,p) for p in unused), "stale branch")
        sources, values = decode(trace,image,evidence)
        return switched, trace, sources, values

    root = Path("/switched")
    actual = (root/"td/check.pnl").read_text()
    log = (root/"td.log").read_text(errors="replace").lower()
    check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0 and
          all(word not in log for word in ("error:", "warning:")) and
          actual[actual.index("Pnl Version:"):] == edited, "vendor route changed")
    new_td = parse((root/"td/design.bit").read_bytes(),"yadan_blink")
    old_td, ref = vendor("base")
    initial = Path("/original/base/delivery/image.bit").read_bytes()
    sites, original = assignment(Path("/original/base/delivery"))
    fields = json.loads(Path("/fields.json").read_bytes())
    hand, _, _ = feedback.read("hand",locate,fields)
    signature = [c.tables for c in feedback.chain(hand)]
    stats = report["detour"]
    delta = changes(new_td,old_td)
    stats.update(known_bits=len(footprint), old_bits=len(old), predicted=len(expected_delta),
                 vendor_delta=len(delta), missing=len(delta-expected_delta),
                 extra=len(expected_delta-delta), cases={})
    for label in ("base","switch","restore"):
        folder = output/label/"delivery"
        raw = (folder/"image.bit").read_bytes()
        image = frames(raw)
        other = new_td if label == "switch" else old_td
        switched, trace, sources, data = read(image)
        check(switched == (label=="switch"), "unexpected route")
        change = changes(image,frames(initial))
        check(change == (expected_delta if switched else set()), "native transfer")
        if not switched:
            check(raw == initial, "base or restore changed")
        row = stats["cases"][label] = dict(changed=len(change), selected=len(data),
                                          wrong=sum(at(image,p)!=at(other,p) for p in footprint))
        check((switched,trace,sources,data)==read(other), "vendor path")
        check(not row["wrong"], "vendor field value")
        check(not any(at(image,p) for p in footprint - positions(table) - data.keys()), "unused fields")
        pairs, _, receipt = logic.read(folder)
        placement, used = assignment(folder)
        removed = original - used
        added = used - original
        row.update(removed=len(removed), added=len(added), rerouted_nets=len({n for n,_ in removed|added}))
        check(len(removed) == (len(earlier) if switched else 0) and
              len(added) == (len(alternate) if switched else 0) and
              row["rerouted_nets"] == int(switched), "other net changed")
        if label == "base":
            package = receipt["data_sha256"]
        check(package == receipt["data_sha256"] and sites == placement and
              arcs(receipt["device_bindings"]) == graph, "changed package or placement")
        check(routes.actual(folder,receipt,pairs,trace,sources)==54, "route count")
        cells, _ = feedback.project(edited if switched else ref,image,locate,fields)
        for lamp in (0,1):
            check(not feedback.replay(cells,"count","xumi$sys$release",signature,lamp), "image behavior")
        logic.full(pairs,feedback.chain(cells),0)
        row.update(nets=54, pins=len(trace["paths"]), states=2*feedback.STATES, circuit_states=2*feedback.STATES)
        if switched:
            stale = next(p for p in old.keys()-new.keys() if old[p])
            absent = next(p for p in new.keys()-old.keys() if new[p])
            stats["faults"] = [reject("stale branch",read,flip(raw,stale)),
                               reject("unrecognized or duplicate selector",read,flip(raw,absent))]
    check(delta == expected_delta, "vendor frame difference")
    report.update(revision=REVISION, restored=True, board="not_run", timing="not_verified")


def route(report, plan, traces, evidence, prior):
    check(len(plan["paths"]) == 88, "missing baseline")
    text = Path("/reference/base.pnl").read_text()
    stats = report["detour"] = {}
    (depth,path,steps), incoming = discover(plan,*evidence[:2],text,prior,stats)
    sink = path[-1]
    stats.update(new_hops=depth, old_hops=len(plan["paths"][sink]),
                 new_bits=sum(len(v) for _,v in steps))
    edited = edit(text,path,steps,traces)
    if sys.argv[1] == "detour":
        prepare(plan,path,steps,edited)
    else:
        compare(report,plan,evidence,path,steps,edited,incoming)
