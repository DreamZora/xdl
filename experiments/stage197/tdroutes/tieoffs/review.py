"""Independent terminal/code checks, including explicit zeros and complete frame differences."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import sys
import tomllib

from coverage import records
from edit import INTERVAL
from fanout import flip
from frames import check, parse
from pins import at, changes
from projection import frames
from readback import reject
from trees import edges
import feedback
import logic
import ties


def verify_contacts(endpoints, values, pairs, report):
    for name, fields in values.items():
        if name.endswith("_mi2"):
            continue
        owner = endpoints[name][0]
        cell, site = pairs[owner]
        check(cell["kind"].startswith("adder:") and "tie_"+name in site["resources"], "unused tie")
        emitted = {w["bit"]:int(w["value"]) for w in site["writes"]}
        check(fields.items() <= emitted.items(), "missing explicit arithmetic selector")
    wire, = [n for n in values if n.endswith("_mi2")]
    src, supply = pairs["gnd"]
    sink, register = pairs[endpoints[wire][0]]
    check(src["kind"] == "truth:0" and sink["inputs"]["D"] == src["outputs"]["O"], "release source")
    check([supply["x"], supply["y"]] == [register["x"], register["y"]] and
          register["pins"]["data"] == wire, "release assignment")
    physical = report["device_bindings"]
    edge, = [e for e in physical["switches"] if e["name"] == "tie_release"]
    check(physical["wires"][edge["from"]] == supply["pins"]["p"]
          and physical["wires"][edge["to"]] == wire and not edge["invert"]
          and {w["bit"]:int(w["value"]) for w in edge["writes"]} == values[wire], "release selector")
    return src["outputs"]["O"], [edge["from"], edge["index"]]


def cross(endpoints, profiles, locate):
    wanted = {ties.split(s)[2] for s in endpoints}
    counts = Counter()
    used = Counter()
    places = set()
    cases = json.loads(Path("/history.json").read_bytes())
    check(len(cases) == len(set(cases)) == 72, "archive count")
    for case in cases:
        image = parse((Path("/images")/case).read_bytes(), case.split("/")[0])
        for x, y, name, source in records(case, Counter()):
            if name not in wanted or source != ties.GROUND:
                continue
            counts["receivers"] += 1
            if name not in profiles:
                counts["unmeasured"] += 1
                continue
            fields = ties.choices(profiles, name)[source]
            origin = locate(f"x{x}y{y}z0")[0]
            check(all(at(image, origin+p) == value for p,value in fields.items()), "archive selector")
            places.add((x, y))
            used[name] += 1
            counts["checked"] += 1
            counts["bits"] += len(fields)
    return dict(layouts=len(cases), tiles=len(places), observations=counts,
                terminal_classes=len(used), mismatches=0)


def inspect(result, endpoints, values, profiles, locate, table):
    faults = result["rejections"] = []
    previous = ties.occupied(table)
    added = {p:v for group in values.values() for p,v in group.items()}
    check(len(previous)==2927 and previous.isdisjoint(added), "overlay")
    controls = json.loads(Path("/cases.json").read_bytes())
    other, _, _ = feedback.read("hand", locate, json.loads(Path("/fields.json").read_bytes()))
    signature = [item.tables for item in feedback.chain(other)]
    cases = result["cases"] = {}
    for name, (key, init, clock, diff) in controls.items():
        physical = Path("/vendor", name)
        text = (physical/"check.pnl").read_text()
        check(ties.read_sources(text) == endpoints, "moved terminal")
        vendor = parse((physical/"design.bit").read_bytes(), "yadan_blink")
        root = Path("/actual", name, "delivery")
        raw = (root/"image.bit").read_bytes()
        image = frames(raw)
        observed = ties.decode(image, endpoints, profiles, locate)
        check(observed == added == ties.decode(vendor, endpoints, profiles, locate), "code disagreement")
        baseline = frames(Path("/prior",name,"image.bit").read_bytes())
        check(changes(image, baseline) == {p for p,v in added.items() if v}, "unrelated write")
        check(all(at(image,p) == at(vendor,p) for p in previous), "previous coverage")
        layout = json.loads((root/"layout.json").read_bytes())
        pairs, _, report = logic.read(root)
        zero, edge = verify_contacts(endpoints, values, pairs, report)
        check(layout["routes"][str(zero)] == [edge], "release route")
        cells, _ = feedback.project(text, image, locate, json.loads(Path("/fields.json").read_bytes()))
        for lamp in (0, 1):
            check(not feedback.replay(cells,"count","xumi$sys$release",signature,lamp,INTERVAL[key]-1,init),
                  "image feedback")
        logic.full(pairs, feedback.chain(cells), init, INTERVAL[key]-1)
        if name == "base":
            original, first, ref, identity = raw, image, vendor, report["data_sha256"]
            net, = [n for n in text.split("\n\tnet ")[1:] if n.startswith(feedback.ZERO+"\n")]
            route = edges(net)
            tie = next(i for i,(s,_) in enumerate(route) if s.endswith(".gnd"))
            faults.append(reject("constant path", ties.verify_paths, route[:tie]+route[tie+1:], endpoints))
            for origin in ("x0y0.gnd", route[tie][0].replace("gnd","vcc")):
                bad = route.copy()
                bad[tie] = origin, bad[tie][1]
                faults.append(reject("constant path", ties.verify_paths, bad, endpoints))
            broken = deepcopy(pairs)
            broken["gnd"][0]["kind"] = "truth:1"
            faults.append(reject("release source", verify_contacts, endpoints, values, broken, report))
            broken, unchanged, receipt = logic.read(Path("/actual/omission/delivery"))
            check(unchanged == raw, "zero omission should not change bytes")
            faults.append(reject("missing explicit arithmetic selector", verify_contacts, endpoints, values,
                                 broken, receipt))
            counts = Counter()
            for fields in values.values():
                p = next(p for p, v in fields.items() if v)
                reject("not a ground selector", ties.decode, flip(raw, p), endpoints, profiles, locate)
                counts["ones"] += 1
                p = next(p for p, v in fields.items() if not v)
                reject("not a ground selector", ties.decode, flip(raw, p), endpoints, profiles, locate)
                counts["zeros"] += 1
            result["valid_crc_faults"] = counts
            check(ties.decode(image, endpoints, profiles, locate) == added, "source recovery")
        delta = changes(image, first)
        check(delta == changes(vendor, ref) and len(delta) == diff, "full frame difference")
        check(report["data_sha256"] == identity, "device revision")
        cases[name] = dict(changes=len(delta), absolute=len(previous)+len(added),
                           wrong=0, frames=len(image), states=2*feedback.STATES,
                           switch_delays_missing=report["unknown_switch_delays"])
        if name == "restore":
            check(original == raw, "restoration")
            result["restored"] = True


def main(result):
    text = Path("/divider.pnl").read_text()
    endpoints = ties.read_sources(text)
    profiles, locate = ties.calibration()
    values = ties.fields(endpoints, profiles, locate)
    total = sum(len(x) for x in values.values())
    ones = sum(sum(x.values()) for x in values.values())
    result.update(terminals=len(endpoints), matched=len(values), bits=total,
                  selected_ones=ones, selected_zeros=total-ones)
    expected = (36, 386, 87) if Path("/e7.json").exists() else (33, 359, 66)
    check((len(values), total, ones) == expected, "selector inventory")
    table = tomllib.loads(Path("/expanded.toml").read_text())
    action = sys.argv[1]
    if action == "prepare":
        result.update(graph=ties.inventory(endpoints))
        ties.emit(table, endpoints, values)
    elif action == "cross":
        result.update(history=cross(endpoints, profiles, locate))
    elif action == "audit":
        result.update(revision=Path("/actual/revision.txt").read_text().strip(),
                      timing="not_verified", board="not_run")
        inspect(result, endpoints, values, profiles, locate, table)


if __name__ == "__main__":
    result = {}
    try:
        main(result)
    finally:
        print(json.dumps(result, indent=2))
