"""Locate candidate explanations for unresolved ones, never deriving a code from the target."""
from collections import Counter, defaultdict
from copy import deepcopy
import json
from pathlib import Path
import sys

from frames import check, parse
import gaps
import paths
from pins import at, changes
from prior import CASES
import routes
from scope import active, additions, audit_expansion, faults, footprint, load
from tiles import split, tile
from trees import edges


def grid(profiles, locate):
    """Use offsets in trained logic tiles only. Preserve every coincident candidate."""
    origin = locate("x1y56z0")[0]
    local = defaultdict(list)
    for destination, codes in profiles.items():
        offsets = next(iter(codes.values())).keys()
        check(all(code.keys() == offsets for code in codes.values()), "partial route word")
        for pos in offsets:
            local[pos].append(("route", destination))
    rows = json.loads(Path("/fields.json").read_bytes())
    for group in [*rows.values(), locate("x1y56z0"), locate("x1y56z1")]:
        for p in group:
            local[p-origin].append(("table", None))
    controls = json.loads(Path("/controls.json").read_bytes())
    for entries in controls.values():
        for p,_ in entries:
            local[p-origin].append(("control", None))
    counts = Counter(kind for products in local.values() for kind,_ in products)
    check(counts == dict(route=1042, table=192, control=24), "tile model")
    return local


def drivers(text):
    sources = defaultdict(set)
    for net in text.split("\n\tnet ")[1:]:
        tag = net.splitlines()[0].strip()
        kind = {"clk_dup_1":"clock", "key_n_dup_1":"reset", "_al_n0":"low", "led_dup_3":"output",
                "xumi$sys$release[1]":"release"}.get(tag, "other")
        for src,dst in edges(net):
            x,y,name = split(dst.replace(".", "_", 1))
            sx,sy,label = split(src.replace(".", "_", 1))
            sources[x,y,name].add(((sx-x,sy-y,label),kind))
    return sources


def grid_candidates(missing, profiles, locate):
    local = grid(profiles, locate)
    aliases = defaultdict(list)
    for x in range(1,40):
        for y in range(1,71):
            if not tile(x,y):
                continue
            base = locate(f"x{x}y{y}z0")[0]
            for p in missing:
                for kind,label in local.get(p-base, ()):
                    aliases[p].append((x,y,base,kind,label))
    return aliases


def classify(missing, profiles, locate, td, text, plan):
    aliases = grid_candidates(missing, profiles, locate)
    sources = drivers(text)
    summary = Counter()
    by_wire = defaultdict(Counter)
    for p in sorted(missing):
        if not aliases[p]:
            summary["outside_model"] += 1
            continue
        if len(aliases[p]) != 1:
            summary["multiple_candidates"] += 1
            continue
        (x,y,base,kind,label), = aliases[p]
        if kind != "route":
            summary[kind] += 1
            continue
        incoming = sources[x,y,label]
        if not incoming:
            summary["destination_absent"] += 1
            continue
        if len(incoming) != 1:
            summary["multiple_drivers"] += 1
            continue
        (driver,net), = incoming
        codes = profiles[label]
        if driver not in codes:
            state = "unknown_driver"
        elif any(at(td,base+k) != v for k,v in codes[driver].items()):
            state = "word_mismatch"
        elif sum(word == codes[driver] for word in codes.values()) > 1:
            state = "ambiguous_word"
        else:
            state = "word_matches"
        summary[state] += 1
        by_wire[state][net] += 1
    check(sum(summary.values()) == len(missing), "incomplete accounting")
    spare, = plan["passes"].keys() - plan["active"].keys()
    src,expected = plan["passes"][spare]
    check(routes.read_pass(td, src, expected) == expected, "spare table")
    return dict(unknown_ones=len(missing), by_candidate=summary, by_net=by_wire,
                spare_table=dict(rows=len(expected), ones=sum(expected.values()),
                                 among_missing=len(missing & expected.keys())))


def audit():
    check(Path("/revision.txt").read_text().strip() == sys.argv[1], "build")
    text = Path("/divider.pnl").read_text()
    original = load("/before/device.toml")
    pilot, expanded = load("/pilot.toml"), load("/expanded.toml")
    # The first route model predates pass-through pools; the bound set must be empty.
    check(not pilot.get("pools"), "pilot pools")
    pilot["pools"] = {}
    previous = footprint(pilot)
    current = footprint(expanded)
    profiles, locate = gaps.install()
    initial = deepcopy(profiles)
    short, _ = paths.analyze(original, text, profiles, locate)
    bridge, _ = paths.analyze(original, text, profiles, locate, True)
    full, stats = paths.extend(original, text, profiles, locate, bridge)
    check(stats["expansion"]["codes"] == 340, "additional profiles")
    check(short["paths"].items() <= full["paths"].items(), "withdrawn path")
    check(short["active"].items() <= full["active"].items(), "withdrawn step")
    extra = defaultdict(dict)
    for dst,(_, levels) in full["active"].items():
        if dst not in short["active"]:
            group = extra["table" if dst in full["passes"] else "routing"]
            check(group.keys().isdisjoint(levels), "step collision")
            group.update(levels)
    check(len(full["paths"]) == 73 and len(full["active"]) == 185 and len(previous) == 2287
          and len(current) == 2927 and current == previous.union(*extra.values()), "expansion")
    report = dict(revision=sys.argv[1], cases={}, board="not_run", timing="not_verified")
    for case,(key,_,_,_) in CASES.items():
        root = Path("/"+case)
        td = parse((root/"td.bit").read_bytes(), "yadan_blink")
        before, old = active(pilot, root/"pilot", key)
        after, new = active(expanded, root/"expanded", key)
        selected = additions(old, new, previous, current)
        for image, plan, book, n in [(before, short, initial, 1307), (after, full, profiles, 1947)]:
            routes_read, values = routes.decode(plan, image, book, locate)
            check(len(values) == n and routes.decode(plan, td, book, locate) == (routes_read,values),
                  "readback")
        report["cases"][case] = audit_expansion(before, after, td, previous, extra, committed=selected)
        missing = changes(td,after)
        if case == "base":
            first = missing
            report["rejected"] = faults(before, after, td, previous, extra, selected)
            report["expanded"] = classify(missing, profiles, locate, td, text, full)
            if Path("/combined.toml").exists():
                graph = load("/combined.toml")
                combined, actual = active(graph, root/"combined", key)
                points = footprint(graph)
                committed = additions(new, actual, current, points)
                check(current.union(committed) == points, "combined inactive settings")
                audit_expansion(after, combined, td, current, dict(selected=committed), committed=committed)
                report["combined_revision"] = Path("/combined-revision.txt").read_text().strip()
                report["combined_bits"] = len(points)
                report["combined"] = classify(changes(td,combined), profiles, locate, td, text, full)
        check(missing == first, "different unresolved bits")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    audit()
