"""Derive programmable reset branches from a frozen graph and calibration data."""
from collections import Counter
import json
from pathlib import Path
import re
import tomllib

import conductors
import gaps
import learn
from frames import check
from model import toml
from sr import resources, topology
from tiles import split, tile


def source_rows(name, point, options):
    if point == "x9y2_w6beg3" or (point == "x16y13_s2beg0" and Path("/key.json").exists()):
        options = options.copy()
        release = point == "x9y2_w6beg3"
        values = json.loads(Path("/turn.json" if release else "/key.json").read_bytes())
        mask = sorted(next(iter(options.values())))
        row = dict(zip(mask, values, strict=True))
        key = (0, 0, "s6end3" if release else "w6end0")
        check(name == ("w6beg3" if release else "s2beg0") and key not in options
              and any(values) and row not in options.values(),
              "bad additional code")
        options[key] = row
    return options


def prepare(text, out):
    profiles, locate = gaps.install()
    learn.extend(profiles)
    shift = json.loads(Path("/alignment.json").read_bytes())["shift"]
    detail, trails, incoming, exits = topology(text, profiles)
    users = resources(text)
    check(len(trails) == 14 and len(detail) == 35, "reset inventory")
    selectors = {}
    unknown = {}
    counters = Counter()
    for point, row in detail.items():
        x, y, name = split(point)
        local = row["key"]
        predecessor, = row["possible"]
        options = source_rows(name, point, profiles[name])
        if x == 40 and Path("/edge.json").exists():
            edge = json.loads(Path("/edge.json").read_bytes())
            check(predecessor == edge["source"] and point == edge["target"], "unexpected pad edge")
            values = dict(edge["fields"])
            check(len(values) == len(edge["fields"]) and set(values.values()) <= {0,1}
                  and any(values.values()), "pad code")
            selectors[point] = predecessor, values, frozenset((tuple(sorted(values.items())),))
            counters["edge"] += 1
            continue
        if tile(x,y):
            offset = 0
        elif x == 16 and re.fullmatch(r"[nesw][12]beg\d+", name):
            offset = shift
        else:
            unknown[point] = "outside"
            continue
        if local not in options:
            unknown[point] = "missing"
            continue
        code = options[local]
        aliases = [src for src, bits in options.items() if bits == code]
        if len(aliases) > 1:
            actual = [conductors.at_site(x, y, name, k, exits, incoming) for k in aliases]
            expected = split(predecessor)
            if not all(term == (expected[0]-x, expected[1]-y, expected[2]) for term in actual):
                unknown[point] = "ambiguous"
                continue
            counters["same_conductor"] += 1
        if not any(code.values()):
            unknown[point] = "zero"
            continue
        origin = locate(f"x{x}y{y}z0")[0]+offset
        values = {origin+p:v for p,v in code.items()}
        choices = {tuple(sorted((origin+p, v) for p,v in r.items())) for r in options.values()}
        selectors[point] = predecessor, values, choices
        counters["special" if offset else "ordinary"] += 1
    by_source = {}
    for source in ("release", "key_n"):
        destinations = {d:v for (k,d),v in users.items() if k == source}
        selected = {node for d in destinations for node in trails[d]}
        by_source[source] = dict(ends=len(destinations), registers=sum(len(v) for v in destinations.values()),
                                 switches=len(selected), usable=len(selected & selectors.keys()),
                                 unresolved=Counter(unknown[d] for d in selected if d in unknown))
    out.update(groups=by_source, choices=counters)
    complete = Path("/edge.json").exists()
    if complete:
        check(len(selectors) == 35 and not unknown, "incomplete key route")
    return selectors, trails, users


def make(report):
    text = Path("/divider.pnl").read_text()
    selectors, trails, users = prepare(text, report)
    part = tomllib.loads(Path("/part/device.toml").read_text())
    used = {w["bit"] for s in part["sites"]+part["switches"] for w in s.get("writes", [])}
    used.update(part["modes"]["ten"]["nodes"][0]["offsets"])
    check(len(used) == 2927, "original scope")
    paths = {}
    roots = {}
    for (source, dst), sinks in users.items():
        chain = []
        for wire in trails[dst]:
            if wire not in selectors:
                break
            chain.append(wire)
        # If the key's input pad is unknown, only a final, continuous
        # chain beginning at an explicit internal observation is possible.
        if source == "release":
            check(chain == trails[dst], "cannot reconstruct the release trunk")
        if not chain:
            continue
        paths[dst] = chain
        upstream = selectors[chain[-1]][0]
        check(roots.setdefault(upstream, source) == source, "root conflict")
        for site in part["sites"]:
            if site["resources"][0] in sinks:
                check(site["pins"]["clear"] == source, "original reset driver")
                site["pins"]["clear"] = dst
    active = sorted({node for route in paths.values() for node in route})
    check(not set(active).intersection(part["wires"]), "wire alias")
    part["wires"].extend(active)
    touched = set()
    edges = {}
    for index, dst in enumerate(active):
        prior, values, _ = selectors[dst]
        label = f"reset{index}"
        check(used.isdisjoint(values) and touched.isdisjoint(values), "field alias")
        touched.update(values)
        edges[dst] = label
        part["switches"].append(dict(name=label, to=dst, writes=[dict(bit=p, value=bool(v))
                                                               for p,v in sorted(values.items())],
                                     **{"from":roots.get(prior, prior)}))
    part["revision"] = "reset-inputs-"+str(len(active))

    def store(file):
        with Path("/out",file).open("x") as dst:
            for k,v in part.items():
                print(k+"="+toml(v),file=dst)

    store("device.toml")
    for name in ("base","all","restore","cut","leaf"):
        data = json.loads(Path("/part", ("base" if name in ("cut", "leaf") else name)+".json").read_bytes())
        if name in ("cut","leaf"):
            target = "x9y2_w6beg3" if name == "cut" else "x2y2_sr3"
            data.setdefault("disabled_switches", []).append(edges[target])
        with Path("/out", name+".json").open("x") as dst:
            json.dump(data, dst)
    branch, = [s for s in part["switches"] if s["name"] == edges["x9y2_w6beg3"]]
    first = next(s for s in part["sites"] if s["name"] == "segment0")["writes"][0]
    branch["writes"].append(dict(bit=first["bit"], value=not first["value"]))
    store("conflict.toml")
    report.update(admitted=len(paths), complete=sum(route == trails[d] for d, route in paths.items()),
                  hops=sum(map(len,paths.values())), distinct=len(active), new_bits=len(touched),
                  total_bits=len(touched)+len(used))
