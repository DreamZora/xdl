"""Reconstruct each measured branch before consulting the placed native netlist."""
from collections import Counter, defaultdict
from pathlib import Path
import json
import tomllib

import events
import logic
import route
from fanout import flip
from frames import check, parse
from pins import at, changes
from projection import frames
from readback import reject
from trees import edges


def decode(data, choices, paths):
    wires = {}
    touched = {}
    for dst, trace in paths.items():
        point = dst
        for expected in trace:
            check(point == expected, "disconnected trace")
            upstream, fields, options = choices[point]
            row = {p:at(data,p) for p in fields}
            check(tuple(sorted(row.items())) in options and row == fields, "wrong source")
            check(wires.setdefault(point, upstream) == upstream, "conflicting driver")
            touched.update(row)
            point = upstream
    return wires, touched


def actual(folder, pairs, receipt, sources, wires, paths, users):
    cells = {c["name"]:c for c,_ in pairs.values()}
    drivers = {"release":cells["xumi$sys$release[1]"]["outputs"]["Q"],
               "key_n":cells["key_n"]["outputs"]["O"]}
    table = receipt["device_bindings"]
    names = table["wires"]
    layout = json.loads((folder/"layout.json").read_bytes())
    switches = {(s["from"],s["index"]):s for s in table["switches"]}
    routed = {}
    for net, hops in layout["routes"].items():
        for src, n in hops:
            item = switches[src,n]
            if not item["name"].startswith("reset"):
                continue
            dst = names[item["to"]]
            check(dst not in routed and not item["invert"], "duplicate or inverted branch")
            routed[dst] = (names[src],int(net))
    check(wires.keys() == routed.keys(), "missing or extra route")
    sinks = defaultdict(set)
    for cell, site in pairs.values():
        if "ARST" not in cell["inputs"] or cell["name"] == "pad":
            continue
        pin = site["pins"]["clear"]
        expected = next(k for k,n in drivers.items() if n == cell["inputs"]["ARST"])
        sinks[expected,pin].add(site["resources"][0])
    check(sinks == users, "SR pins")
    for dst, trace in paths.items():
        key = sources[dst]
        for node in trace:
            src, net = routed[node]
            check(net == drivers[key], "incorrect root")
            check(src == (wires[node] if node != trace[-1] else key), "missing path or wrong source")
    return dict(used=len(routed), fanout=Counter(len(v) for v in sinks.values()))


def audit(result):
    text = Path("/divider.pnl").read_text()
    selectors, trails, users = route.prepare(text, result)
    sources = {dst:src for src,dst in users}
    paths = {}
    for dst, trail in trails.items():
        path = []
        for node in trail:
            if node not in selectors:
                break
            path.append(node)
        check(path, "empty reset path")
        paths[dst] = path
    table = tomllib.loads(Path("/part/device.toml").read_text())
    old_fields = {w["bit"] for item in table["sites"]+table["switches"] for w in item.get("writes",[])}
    old_fields.update(table["modes"]["ten"]["nodes"][0]["offsets"])
    check(len(old_fields) == 2927, "previous field count")
    result.update(revision=Path("/native/revision.txt").read_text().strip(), cases={}, board="not_run",
                  timing="not_verified", complete=sum(p == trails[d] for d,p in paths.items()))
    complete = Path("/edge.json").exists()
    if complete:
        check(all(p == trails[d] for d,p in paths.items()), "incomplete reset paths")
    prior_routes = {block.splitlines()[0].strip():edges(block)
                    for block in text.split("\n\tnet ")[1:]
                    if block.splitlines()[0].strip() in ("key_n_dup_1","xumi$sys$release[1]")}
    for name, (key,init,clock,n) in json.loads(Path("/cases.json").read_bytes()).items():
        folder = Path("/native",name,"delivery")
        vendor_folder = Path("/td",name)
        vendor_text = (vendor_folder/"check.pnl").read_text()
        vendor = parse((vendor_folder/"design.bit").read_bytes(),"yadan_blink")
        selected = [block for block in vendor_text.split("\n\tnet ")[1:]
                    if block.splitlines()[0].strip() in prior_routes]
        check(len(selected) == len(prior_routes) == 2 and
              {b.splitlines()[0].strip():edges(b) for b in selected} == prior_routes, "reference routes")
        raw = (folder/"image.bit").read_bytes()
        image = frames(raw)
        links, values = decode(image, selectors, paths)
        if complete:
            check(len(links) == 35 and len(values) == 238, "complete reset scope")
        check(decode(vendor, selectors, paths) == (links, values), "TD selector mismatch")
        check(old_fields.isdisjoint(values), "field collision")
        check(all(at(image,p) == at(vendor,p) for p in old_fields), "prior changed")
        previous = frames(Path("/prior",name,"delivery/image.bit").read_bytes())
        check(changes(image,previous) == {p for p,v in values.items() if v}, "outside route")
        if name == "base":
            original, first, old = raw, image, vendor
            bad = []
            for label in sorted(links):
                bit = next(iter(selectors[label][1]))
                bad.append(reject("wrong source", decode, flip(raw, bit), selectors, paths))
            result["faults"] = bad
            check(decode(image, selectors, paths) == (links,values), "recovery")
        delta = changes(image,first)
        check(len(delta) == n and delta == changes(vendor,old), "payload delta")
        if name == "restore":
            check(raw == original, "byte restoration")
        pairs, _, receipt = logic.read(folder)
        physical = actual(folder, pairs, receipt, sources, links, paths, users)
        if name == "base":
            identity = receipt["data_sha256"]
        check(receipt["data_sha256"] == identity, "package changed")
        summary = result["cases"][name] = dict(key=key,init=init,clock=clock,delta=n,prior=len(old_fields),
                                             bits=len(values), ones=sum(values.values()), wrong=0, **physical)
        summary["events"] = events.audit(pairs,init,key)
    result["restored"] = True
