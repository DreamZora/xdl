"""Reject ambiguous conductors and overlapping commitments before building a larger graph."""
from collections import Counter, defaultdict
from copy import deepcopy
import json
from pathlib import Path
import sys
import tomllib

import conductors
from frames import check
import gaps
import learn
import paths
from tiles import split, tile
from trees import edges


def spellings(text):
    for net in text.split("\n\tnet ")[1:]:
        links = [(a.replace(".", "_", 1), b.replace(".", "_", 1)) for a, b in edges(net)]
        wires = {dst: src for src, dst in links}
        check(len(wires) == len(links), "multiple drivers")
        yield wires


def adjacency(text):
    # Do not collapse equal (start, end) pairs in the physical inventory.
    wanted = {dst for wires in spellings(text) for dst in wires}
    for plan in Path("/plans").glob("*/*"):
        wanted.update(b.replace(".", "_", 1) for _, b in edges(plan.read_text()))
    graph = defaultdict(list)
    nodes = set()
    with Path("/full.dmp").open() as files:
        for line in files:
            src, sep, row = line.partition(":")
            if sep and src.startswith("x"):
                nodes.add(src)
                for dst in row.split():
                    if dst in wanted:
                        graph[dst].append(src)
    check(len(nodes) == 649774, "incomplete topology")
    return nodes, graph, paths.exits(graph, nodes)


def relative(source, target):
    x, y, name = split(target)
    a, b, label = split(source)
    return x, y, name, (a-x, b-y, label)


def previous(text):
    table = tomllib.loads(Path("/before/device.toml").read_text())
    profiles, locate = gaps.install()
    learn.extend(profiles)
    old, scope = paths.analyze(table, text, profiles, locate, True)
    check(len(old["target"]) == 88 and scope["outcomes"] == dict(verified=73, outside=5,
          ambiguous_code=4, unknown_source=6), "baseline receivers")
    check((scope["wires"], scope["steps"], scope["selected_bits"], scope["alternatives"])
          == (47, 185, 1947, 126), "baseline graph")
    return old, profiles, locate


def trace(text, prior, profiles):
    nodes, incoming, exits = adjacency(text)
    result = {}
    for wires in spellings(text):
        for receiver in sorted(wires.keys() & prior["target"].keys()):
            check(receiver not in result, "shared terminal")
            root = prior["target"][receiver][2]
            target = receiver
            trace = result[receiver] = {}
            while target != root:
                check(target not in trace and target in wires, "cycle or open route")
                alias = wires[target]
                x, y, name, key = relative(alias, target)
                options = conductors.possible(alias, wires, nodes, incoming[target])
                if target in prior["passes"]:
                    check(not options and prior["passes"][target][0] == alias, "borrowed edge")
                    reason = "pass"
                    src = alias
                else:
                    if len(options) > 1 and alias not in nodes:
                        chosen = conductors.at_site(x, y, name, key, exits, incoming)
                        if chosen:
                            u, v, pin = chosen
                            code = f"x{x+u}y{y+v}_{pin}"
                            if options.count(code) == 1:
                                options = [code]
                    if len(options) != 1:
                        trace[target] = None, alias, "no_unique_arc"
                        break
                    src, = options
                    # The physical arc proves connectivity but not its code.
                    codes = profiles.get(name)
                    if not tile(x, y):
                        reason = "outside"
                    elif not codes:
                        reason = "missing_field"
                    elif key not in codes:
                        reason = "unknown_source"
                    elif sum(v == codes[key] for v in codes.values()) != 1:
                        reason = "ambiguous_code"
                    elif not any(codes[key].values()):
                        reason = "zero_code"
                    else:
                        reason = "confirmed"
                trace[target] = src, alias, reason
                target = src
            if receiver in prior["paths"]:
                check(list(trace) == prior["paths"][receiver], "old path")
                check(all(prior["active"][dst][0] == hop[0] for dst, hop in trace.items()), "old driver")
    check(result.keys() == prior["target"].keys(), "receiver set")
    return result, incoming


def inventory(traces):
    sequence = Counter()
    first = Counter()
    visits = Counter()
    unique = defaultdict(set)
    for trace in traces.values():
        missing = []
        for dst, (_, _, reason) in trace.items():
            if reason not in ("pass", "confirmed"):
                missing.append(reason)
                visits[reason] += 1
                unique[reason].add(dst)
        if missing:
            first[missing[0]] += 1
            sequence[" -> ".join(missing)] += 1
    return dict(initial=first, occurrences=visits, different={k: len(v) for k,v in unique.items()},
                sequences=sequence, terminals=len(traces), complete=len(traces)-sum(first.values()))


def select(prior, traces, evidence):
    """A gap never stops the inventory, but stops the *whole* sink path from being admitted."""
    from decode import explain
    profiles, locate, incoming, proofs, boundary = evidence
    plan = deepcopy(prior)
    pending = {}
    for receiver, trace in traces.items():
        failure = {}
        choices = {}
        for target, (src, alias, _) in trace.items():
            if target in prior["passes"]:
                choices[target] = prior["passes"][target]
                continue
            x, y, name, key = relative(alias, target)
            if not tile(x, y):
                if target not in boundary:
                    failure[target] = "outside"
                    continue
                fields = dict(boundary[target]["writes"])
            else:
                code = profiles.get(name, {}).get(key)
                if not code:
                    failure[target] = "unknown_source" if name in profiles else "missing_field"
                    continue
                base = locate(f"x{x}y{y}z0")[0]
                fields = {base+p:v for p,v in code.items()}
            status = explain(target, src, fields, *evidence)
            if status != "confirmed" or not any(fields.values()):
                failure[target] = status if status != "confirmed" else "zero_code"
            else:
                choices[target] = (src, fields)
        if failure:
            pending[receiver] = failure
            continue
        check(list(choices) == list(trace), "missing choice")
        plan["paths"][receiver] = list(choices)
        for dst, entry in choices.items():
            check(plan["active"].setdefault(dst, entry) == entry, "incompatible branch")
            src, values = entry
            check(plan["choices"].setdefault(dst, {src:values})[src] == values, "changed choice")
    check(not pending.keys() & prior["paths"].keys(), "lost original route")
    check(len(plan["paths"]) + len(pending) == 88, "terminal ledger")
    seen = set()
    for dst, (src, values) in plan["active"].items():
        check(seen.isdisjoint(values), "shared selector address")
        seen.update(values)
        if dst in prior["passes"]:
            continue
        for candidate, code in plan["choices"][dst].items():
            check(explain(dst, candidate, code, *evidence) == "confirmed", "invalid candidate")
            check(values.keys() == code.keys() and
                  list(plan["choices"][dst].values()).count(code) == 1, "aliased predecessor")
    return plan, pending


def emit(prior, plan, added):
    from model import toml
    table = tomllib.loads(Path("/prior.toml").read_text())
    roots = plan["signals"]
    original = {v["bit"] for site in table["sites"]+table["switches"] for v in site.get("writes", [])}
    original.update(table["modes"]["ten"]["nodes"][0]["offsets"])
    check(len(original) == 2927, "original footprint")
    check(original.isdisjoint(p for n in added for p in plan["active"][n][1]), "shared control")
    table["revision"] = "union-"+str(len(plan["paths"]))
    check(set(table["wires"]).isdisjoint(added), "duplicate name")
    table["wires"].extend(sorted(added))
    new = plan["paths"].keys()-prior["paths"].keys()
    for dst in sorted(new):
        kind, pin, _, expected = plan["target"][dst]
        sites = [s for s in table["sites"] if s["resources"][0] == kind]
        check(sites and all(s["pins"][pin] == expected for s in sites), "wrong direct wire")
        for s in sites:
            s["pins"][pin] = dst
    for i, dst in enumerate(sorted(added)):
        source, values = plan["active"][dst]
        rule = {"name":"hop_union_"+str(i), "from":roots.get(source, source), "to":dst,
                "writes":[dict(bit=p, value=bool(v)) for p,v in sorted(values.items())]}
        if dst in plan["passes"]:
            pool = "pass_"+dst
            check(pool not in table["pools"], "borrowed table already occupied")
            table["pools"][pool] = 1
            rule["claims"] = {pool:1}
        table["switches"].append(rule)

    def store(name):
        with Path("/out", name+".toml").open("x") as stream:
            for key,value in table.items():
                print(key+"="+toml(value), file=stream)

    store("device")
    dst = min(new)
    edges = [row for row in table["switches"] if row["to"] == dst]
    check(edges, "empty disconnection")
    board = json.loads(Path("/before/base.json").read_bytes())
    board.setdefault("disabled_switches", []).extend(e["name"] for e in edges)
    with Path("/out/open.json").open("x") as stream:
        json.dump(board, stream)
    segment, = [s for s in table["sites"] if s["name"] == "segment0"]
    segment["claims"] = {min(table["pools"]):1}
    store("busy")
    del segment["claims"]
    setting = segment["writes"][0]
    for edge in edges:
        edge["writes"].append(dict(bit=setting["bit"], value=not setting["value"]))
    store("conflict")


def main(report):
    text = Path("/divider.pnl").read_text()
    prior, profiles, locate = previous(text)
    traces, incoming = trace(text, prior, profiles)
    stats = report["before"] = inventory(traces)
    check(stats["complete"] == 73 and stats["initial"] ==
          dict(outside=5, ambiguous_code=4, unknown_source=6), "prior gaps")
    if sys.argv[1] == "survey":
        with Path("/out/gaps.json").open("x") as log:
            json.dump({k:v for k,v in traces.items() if k not in prior["paths"]}, log, indent=2)
        return
    import targeted
    from decode import decode, faults

    if Path("/targeted.json").exists():
        report["targeted_codes"] = targeted.install(profiles,locate)
    proofs = json.loads(Path("/aliases.json").read_bytes())
    edge = json.loads(Path("/edge.json").read_bytes())
    boundary = {dst:v for dst,v in edge["links"].items() if split(dst)[1] == 0}
    if Path("/turns.json").exists():
        extra = json.loads(Path("/turns.json").read_bytes())["links"]
        check(boundary.keys().isdisjoint(extra), "conflicting boundary claims")
        boundary.update(extra)
    evidence = profiles, locate, incoming, proofs, boundary
    plan, pending = select(prior,traces,evidence)
    check(edge["paths"].items() <= plan["paths"].items(), "missing edge route")
    for dst, rec in edge["links"].items():
        check(plan["active"][dst] == (rec["src"],dict(rec["writes"])), "changed boundary connection")
    added = plan["active"].keys()-prior["active"].keys()
    report["after"] = dict(complete=len(plan["paths"]), retained=len(prior["paths"]),
                           added=len(plan["paths"])-len(prior["paths"]),
                           switches=len(plan["active"]), alternatives=sum(len(v)-1 for v in plan["choices"].values()),
                           new_bits=sum(len(plan["active"][n][1]) for n in added),
                           aliases=len(proofs.keys() & plan["active"].keys()),
                           boundary=len(boundary.keys() & plan["active"].keys()),
                           passes=len(plan["passes"].keys() & plan["active"].keys()),
                           unresolved=len(pending), gaps=Counter(r for d in pending.values() for r in d.values()))
    with Path("/out/pending.json").open("x") as stream:
        json.dump(pending, stream, indent=2)
    if sys.argv[1] == "prepare":
        emit(prior, plan, added)
    elif sys.argv[1] in ("detour", "compare"):
        from detour import route
        route(report, plan, traces, evidence, prior)
    else:
        from union_check import verify
        verify(report, plan, profiles, locate, lambda image: decode(plan, image, evidence))
        report["decoder_faults"] = faults(plan, added, Path("/production/base/delivery/image.bit").read_bytes(),
                                          evidence)


if __name__ == "__main__":
    report = {}
    try:
        main(report)
    finally:
        print(json.dumps(report, indent=2))
