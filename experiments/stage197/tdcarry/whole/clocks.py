"""Independent, read-only clock tree and reset census. No target-derived field proposals."""
from collections import Counter
import json
import re
import sys
from pathlib import Path

import access
import classify
import feedback
from frames import check, parse
import gaps
import learn
from mesh import load as pair
from readback import reject
from tiles import tile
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
        word = next(iter(codes.values()))
        selected = {anchor+p:at(td,anchor+p) for p in word}
        check(src in codes and used and {anchor+p:v for p,v in codes[src].items()} == selected, "clock route")
        check(points.keys().isdisjoint(selected), "clock word overlap")
        points.update(selected)
        words.append(dict(width=len(selected), high=sum(selected.values()),
                          agreement=sum({anchor+p:v for p,v in entry.items()} == selected for entry in codes.values()),
                          sources=len(codes), complete=len(selected.keys()-original), users=len(used),
                          pad=sum("pad[" in pin for pin in used),
                          tracks=Counter(track(path) for path in used.values())))
    return dict(remainder=counts, words=words, positions=len(points), high=sum(points.values()),
                previous=len(points.keys() & original)), clock, points


def sr_word(name, incoming, row, source, shift):
    code = row["codes"][source]
    conductor = access.source(incoming, name, "SRMUX")
    delta = access.expected_mask(name, "SRMUX", conductor, len(code), extended=True, common=True)
    return {p+shift:v^d for p,v,d in zip(row["positions"],code,delta,strict=True)}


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
        for p,value in sr_word(name, incoming, row, cell.attrs["SRMUX"], shift).items():
            check(p not in total, "duplicate reset")
            total[p] = value
            if at(td,p) != total[p]:
                misses["old" if p in previous else "new"] += 1
    check(len(seen) == 14, "reset census")
    return dict(points=len(total), previous=len(total.keys() & previous), different=misses,
                additional_high=sum(v for p,v in total.items() if p not in previous)), total


def clock_training(profiles, locate):
    codes = profiles["clk1"]
    selected = (0,0,"gclk0")
    check(selected not in codes and len(codes[0,0,"gclk3"]) == 6, "previous scope")
    for name in ("x2y3","x3y2","x19y30"):
        anchor = locate(name+"z0")[0]
        for mask in range(4):
            frames, rails = pair(name, "12", mask)
            values = {p:at(frames,anchor+p) for p in next(iter(codes.values()))}
            if name == "x2y3" and not mask:
                check(values not in codes.values(), "ambiguous rail zero")
                codes[selected] = values
            check(values == codes[0,0,f"gclk{rails[1]}"], "different rail word")
    return codes


def clock_history(names, locate, codes, sr_table, taps):
    counts = Counter()
    samples = set()
    original = locate("x1y56z0")[0]
    for name in names:
        text = Path("/history",name+".pnl").read_text()
        td = parse(Path("/history",name+".bit").read_bytes(), name.split("/")[0])
        rows, terms, _ = endpoints(text, True)
        used = {p[-3] for p in connect(rows, terms).values() if "slice[" in p[-1]}
        occurrences = classify.drivers(text)
        counts["samples"] += 1
        for x,y,node in taps:
            if (x,y,node) in occurrences:
                role = "selected" if f"x{x}y{y}.clk1" in used else "other"
            else:
                role = "not_listed"
            counts["same_site_"+role] += 1
            anchor = locate(f"x{x}y{y}z0")[0]
            values = {p:at(td,anchor+p) for p in next(iter(codes.values()))}
            if role != "selected":
                counts["same_site_clock_match"] += int(any(values == codes[0,0,"gclk"+r] for r in "03"))
        for x,y,node in occurrences:
            if node != "clk1" or not tile(x,y):
                continue
            incoming = occurrences[x,y,node]
            check(len(incoming) == 1, "multiple clock sources")
            (driver, net), = incoming
            if net == "clock":
                check(f"x{x}y{y}.clk1" in used, "not a clock user")
                kind = "clock"
            else:
                kind = "relay"
            counts[kind] += 1
            anchor = locate(f"x{x}y{y}z0")[0]
            raw = {p:at(td,anchor+p) for p in next(iter(codes.values()))}
            if driver not in codes:
                counts[kind+"_unknown"] += 1
                counts[kind+"_confusable"] += int(raw in codes.values())
            else:
                counts[kind+"_checked"] += 1
                counts[kind+"_wrong"] += int(codes[driver] != raw)
                samples.add((x,y))
        incoming = access.access(text)
        for site,attrs in access.slices(text).items():
            row = sr_table[site[-1]]["SRMUX"]
            source = attrs.get("SRMUX")
            if source not in ("SR", "INV"):
                continue
            predicted = sr_word(site, incoming, row, source, locate(site[:-1]+"0")[0]-original)
            counts["routed_reset"] += 1
            counts["wrong_reset"] += int(any(at(td,p) != v for p,v in predicted.items()))
    counts["locations"] = len(samples)
    return counts


def audit():
    profiles, locate = gaps.install()
    learn.extend(profiles)
    graph = load("/combined.toml")
    previous = footprint(graph)
    report = dict(revision=Path("/revision.txt").read_text().strip(), bits=len(previous), cases={})
    codes = clock_training(profiles, locate)
    report["trained"] = dict(sources=len(codes), width=len(next(iter(codes.values()))))
    if Path("/updated.toml").exists():
        updated = load("/updated.toml")
        check(Path("/updated-revision.txt").read_text().strip() == report["revision"], "different build")
        report["updated"] = dict(bits=len(footprint(updated)), active={})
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
        state["reset"]["outside_grid_high"] = len((missing & sr.keys()) -
                classify.grid_candidates(missing, profiles, locate).keys())
        if case == "base":
            first = (missing, clock, points, sr)
        check(first[0] == missing and first[1].keys() == clock.keys() and first[3] == sr, "different residue")
        check(not state["reset"]["different"] and state["intersection"] == 0, "conflicting selector")
        if "updated" in report:
            control = delivered(updated, case, key, clock, points, sr, previous, td, report)
            report["updated"]["active"][case] = control
        report["cases"][case] = state
    files = json.loads(Path("/files.json").read_bytes())
    check(len(files) == len(set(files)) == 180, "history")
    table = json.loads(Path("/constants.json").read_bytes())
    report["history"] = [clock_history(group, locate, codes, table, first[1]) for group in (files[:108],files[108:])]
    for history in report["history"]:
        check(history["clock_wrong"] == history["relay_wrong"] == history["wrong_reset"] == 0, "history mismatch")
    print(json.dumps(report, indent=2))


def prepare():
    profiles, locate = gaps.install()
    learn.extend(profiles)
    codes = clock_training(profiles, locate)
    graph = load("/combined.toml")
    previous = footprint(graph)
    text = Path("/divider.pnl").read_text()
    _, regs = feedback.states(feedback.netlist(text), "count", "xumi$sys$release")
    entries = json.loads(Path("/constants.json").read_bytes())
    base = locate("x1y56z0")[0]
    incoming = access.access(text)
    fields = {}
    bindings = {}
    for cell,_,_ in regs.values():
        x,y,z = cell.xyz
        name = f"x{x}y{y}z{z}"
        shift = locate(f"x{x}y{y}z0")[0]-base
        row = entries[str(z)]["SRMUX"]
        group = sr_word(name, incoming, row, cell.attrs["SRMUX"], shift)
        bindings[f"x{x}y{y}_sr{z}"] = group
    clock = {}
    reset = {}
    for edge in graph["switches"]:
        label = edge["name"]
        if match := re.fullmatch(r"(x\d+y\d+)l([03])", label):
            site, rail = match.groups()
            anchor = locate(site+"z0")[0]
            word = {p+anchor:v for p,v in codes[0,0,"gclk"+rail].items()}
            old = {w["bit"]:w["value"] for w in edge["writes"]}
            check(len(word.keys() & old.keys()) == 2 and all(v == word.get(p,v) for p,v in old.items()),
                  "old tap conflict")
            extra = {p:v for p,v in word.items() if p not in previous}
            check(len(extra) == 4 and sum(extra.values()) == 1, "tap scope")
            check(clock.setdefault(site, extra) == extra, "different rail requirement")
        elif label.startswith("reset") and edge["to"] in bindings:
            word = bindings[edge["to"]]
            extra = {p:v for p,v in word.items() if p not in previous}
            check(len(extra) == 1, "reset scope")
            reset.update(extra)
        else:
            continue
        fields[label] = sorted(extra.items())
    check(len(fields) == 20 and len(clock) == 3 and len(reset) == 14, "switch count")
    check(len(set(reset).union(*clock.values())) == 26, "field overlap")
    with Path("/new/extra.json").open("x") as stream:
        json.dump(fields, stream)
    print(json.dumps(dict(previous=len(previous), reset=len(reset), reset_high=sum(reset.values()),
                          clock=12, clock_high=3, branches=len(fields))))


def exact(actual, expected):
    check(actual.keys() == expected.keys(), "missing selector")
    check(actual == expected, "wrong selector")


def delivered(graph, case, key, clock, leaves, reset, prior, td, report):
    root = Path("/updated", case)
    image, written = active(graph, root, key)
    info = json.loads((root/"report.json").read_bytes())["device_bindings"]
    layout = json.loads((root/"layout.json").read_bytes())
    by_id = {(s["from"],s["index"]):s for s in info["switches"]}
    selected = [by_id[tuple(h)] for path in layout["routes"].values() for h in path]
    expected = {f"x{x}y{y}l{src[2][-1]}" for (x,y,_),src in clock.items()}
    active_clocks = [s for s in selected if re.fullmatch(r"x\d+y\d+l[03]",s["name"])]
    active_reset = [s for s in selected if s["name"].startswith("reset") and
                    re.fullmatch(r"x\d+y\d+_sr[0-3]",info["wires"][s["to"]])]
    check(len(expected) == len(active_clocks) == 3 and len(active_reset) == 14, "active tap count")
    matched = {s["name"] for s in active_clocks}
    check(expected == matched, "wrong active tap")
    for settings,switches in ((leaves,active_clocks), (reset,active_reset)):
        extra = {p:v for p,v in settings.items() if p not in prior}
        actual = {w["bit"]:w["value"] for s in switches for w in s["writes"] if w["bit"] not in prior}
        exact(actual, extra)
        values = {p:at(image,p) for p in settings}
        exact(values, settings)
        check(settings.items() <= written.items(), "omitted selector write")
        if case == "base":
            low = next(p for p,v in extra.items() if v == 0)
            high = next(p for p,v in extra.items() if v == 1)
            faults = report["updated"].setdefault("rejected", [])
            faults.extend([reject("missing selector", exact, {p:v for p,v in actual.items() if p != low}, extra),
                           reject("wrong selector", exact, actual | {high:0}, extra)])
            exact(actual, extra)
    if case == "base":
        other, = {k for k in ("gclk0","gclk3") if all(src[2] != k for src in clock.values())}
        wrong = {k[:-1]+other[-1] for k in matched}
        def users(choices):
            check(choices == matched, "wrong active tap")
        faults.extend([reject("wrong active tap", users, wrong),
                       reject("wrong active tap", users, set(sorted(matched)[1:]))])
        users(expected)
    return dict(rail_0=sum(s["name"].endswith("0") for s in active_clocks),
                       reset=len(active_reset), missing=len(changes(td,image)))


if __name__ == "__main__":
    if sys.argv[1:] == ["prepare"]:
        prepare()
    else:
        audit()
