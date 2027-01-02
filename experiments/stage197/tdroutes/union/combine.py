"""Reject ambiguous conductors and overlapping commitments before building a larger graph."""
from collections import Counter, defaultdict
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


if __name__ == "__main__":
    report = {}
    try:
        main(report)
    finally:
        print(json.dumps(report, indent=2))
