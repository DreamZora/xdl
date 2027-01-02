"""Independent, read-only clock tree and reset census. No target-derived field proposals."""
from collections import Counter
import json
from pathlib import Path

import access
import classify
import feedback
from frames import check, parse
import gaps
import learn
from pins import at, changes
from prior import CASES
from scope import active, footprint, load
from trees import endpoints, connect, track


def observe(text, original, profiles, locate, td, missing):
    aliases = classify.grid_candidates(missing, profiles, locate)
    drivers = classify.drivers(text)
    clock = {}
    counts = Counter()
    for p in missing:
        if p not in aliases:
            counts["outside"] += 1
            continue
        if len(aliases[p]) != 1:
            counts["multiple"] += 1
            continue
        (x,y,base,kind,name), = aliases[p]
        if kind != "route":
            counts[kind] += 1
            continue
        candidates = drivers[x,y,name]
        if len(candidates) != 1:
            counts["no_unique_source"] += 1
            continue
        (src,net), = candidates
        counts[net] += 1
        if net == "clock":
            clock[x,y,name] = src
    rows, terminals, _ = endpoints(text, True)
    paths = connect(rows, terminals)
    check(len(paths) == 15, "endpoint count")
    points = {}
    words = []
    for (x,y,name), src in sorted(clock.items()):
        dest = f"x{x}y{y}.{name}"
        used = {pin:path for pin,path in paths.items() if dest in path}
        codes = profiles[name]
        anchor = locate(f"x{x}y{y}z0")[0]
        selected = {anchor+p:v for p,v in codes[src].items()}
        check(used and all(at(td,p) == v for p,v in selected.items()), "clock route")
        check(points.keys().isdisjoint(selected), "clock word overlap")
        points.update(selected)
        words.append(dict(width=len(selected), high=sum(selected.values()),
                          agreement=sum(entry == codes[src] for entry in codes.values()),
                          sources=len(codes), complete=len(selected.keys()-original), users=len(used),
                          pad=sum("pad[" in pin for pin in used),
                          tracks=Counter(track(path) for path in used.values())))
    return dict(remainder=counts, words=words, positions=len(points), high=sum(points.values()),
                previous=len(points.keys() & original)), clock, points


def resets(text, init, locate, td, previous):
    _, regs = feedback.states(feedback.netlist(text), "count", "xumi$sys$release", init)
    entries = json.loads(Path("/constants.json").read_bytes())
    base = locate("x1y56z0")[0]
    incoming = access.access(text)
    total = {}
    misses = Counter()
    seen = set()
    for cell,_,_ in regs.values():
        x,y,z = cell.xyz
        if cell.xyz in seen:
            continue
        seen.add(cell.xyz)
        name = f"x{x}y{y}z{z}"
        shift = locate(f"x{x}y{y}z0")[0]-base
        row = entries[str(z)]["SRMUX"]
        code = row["codes"][cell.attrs["SRMUX"]]
        test = access.source(incoming, name, "SRMUX")
        delta = access.expected_mask(name, "SRMUX", test, len(code), extended=True, common=True)
        for position, value, correction in zip(row["positions"], code, delta, strict=True):
            p = position+shift
            check(p not in total, "duplicate reset")
            total[p] = value ^ correction
            if at(td,p) != total[p]:
                misses["old" if p in previous else "new"] += 1
    check(len(seen) == 14, "reset census")
    return dict(points=len(total), previous=len(total.keys() & previous), different=misses,
                additional_high=sum(v for p,v in total.items() if p not in previous)), total


def audit():
    profiles, locate = gaps.install()
    learn.extend(profiles)
    graph = load("/combined.toml")
    previous = footprint(graph)
    report = dict(revision=Path("/revision.txt").read_text().strip(), bits=len(previous), cases={})
    for case,(key,init,_,_) in CASES.items():
        root = Path("/"+case)
        text = (root/"check.pnl").read_text()
        td = parse((root/"design.bit").read_bytes(), "yadan_blink")
        image, actual = active(graph, root, key)
        missing = changes(td,image)
        check(missing.isdisjoint(previous) and all(at(td,p) for p in missing), "different base")
        state, clock, points = observe(text, previous, profiles, locate, td, missing)
        state["reset"], sr = resets(text, init, locate, td, previous)
        state["intersection"] = len(points.keys() & sr.keys())
        if case == "base":
            first = (missing, clock, points, sr)
        check(first == (missing,clock,points,sr), "different residue")
        report["cases"][case] = state
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    audit()
