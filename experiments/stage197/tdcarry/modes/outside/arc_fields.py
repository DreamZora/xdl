"""Extract single-edge words off-design; bind to matched, oriented switches."""
from pathlib import Path
import json
import tomllib
import re

import check as reference
from frames import check, parse
from pins import changes, at
from predict import predictor
from probes import skip
from readback import reject
from terminals import SOURCES, EDGES, controls
from variants import body

# Existing observed switch names, not device rules. Each match additionally
# checks the physical source, destination, polarity and original writes.
LINKS = {
    "first_mi5": ["hop115"], "first_mi7": ["hop67"],
    "first_mi3": ["hop3", "hop_union_26"], "alternate_mi5": ["hop_union_28"],
    "first_data": ["p23_d_0_1"], "later_ce": ["p23_ce_0_2"],
    "first_s6": ["reset34"], "later_w6": ["reset33"], "middle_horizontal": ["reset29"],
    "middle_north": ["reset11"], "other_south": ["p23_reset_entry"], "other_east": ["reset9"],
    "bottom_long": ["hop_union_10"], "upper_long": ["hop_union_49"],
    "gate_input": ["hop_union_7"], "top_input": ["hop244"], "middle_local": ["hop135"],
}


def physical(text):
    text = re.sub(r"phyID=\d+", "phyID", body(text))
    return re.sub(r"^\s*(?:MACRO:|INIT_LUT\w+=).+$", lambda m:m[0].upper(), text, flags=re.M)


def read(tag, label, expected):
    name = tag+"_"+label
    root = Path("/observed", name, name)
    check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0, "TD status")
    log = (root/"td.log").read_text(errors="replace")
    check(not re.search("error:|warning:", log, re.I) and
          "Build number = 6.2.3.218141" in log and 'start command "route' not in log, "TD diagnostic")
    check(Path("/plans",name,name+".pnl").read_text() == expected, "request")
    check(physical((root/"td/check.pnl").read_text()) == physical(expected), "physical drift")
    return parse((root/"td/design.bit").read_bytes(), SOURCES[tag].split("/")[0])


def study(summary, locate):
    results = {}
    for tag, source in SOURCES.items():
        plan = body(Path("/original",tag+".pnl").read_text())
        reference = parse(Path("/original",tag+".bit").read_bytes(),source.split("/")[0])
        counts = summary[tag] = {}
        for label, removed in controls(tag).items():
            image = read(tag, label, skip(plan, removed))
            touched = changes(image, reference)
            counts[label] = len(touched)
            if not removed:
                check(not touched, "changed reference")
                continue
            tile, src, dst = EDGES[tag][label].split()
            anchor = locate((tile if tile != "x2y0" else "x2y1")+"z0")[0]
            check(all(at(reference,p) == 1 for p in touched), "unexpected low positions")
            results[tag+"_"+label] = [src, dst, sorted(p-anchor for p in touched)]
    check(results["alternate_mi3"] == results["first_mi3"] and
          results["later_horizontal"] == results["middle_horizontal"], "different repeated words")
    return results


def compatible(settings, registered, existing):
    check(settings, "empty word")
    check(all(registered.get(p,True) for p in settings), "conflicting use")
    add = settings - registered.keys()
    check(add.isdisjoint(existing), "overlapping use")
    return sorted([p,1] for p in add)


def main(summary):
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    measurements = study(summary.setdefault("changes", {}), locate)
    with Path("/out/measurements.json").open("x") as f:
        json.dump(measurements,f)
    graph = tomllib.loads(Path("/combined.toml").read_text())
    used = {w["bit"] for item in graph["sites"]+graph["switches"] for w in item.get("writes", [])}
    used.update(graph["modes"]["ten"]["nodes"][0]["offsets"])
    check(len(used) == 4205, "footprint")
    for tag in ("ingress", "switches"):
        used.update(p for rows in json.loads(Path("/"+tag+".json").read_bytes()).values() for p, _ in rows)
    edges = {s["name"]:s for s in graph["switches"]}
    text = Path("/target.pnl").read_text()
    stats = summary["paired"] = {}
    extras = {}
    for key, choices in LINKS.items():
        src,dst,locations = measurements[key]
        for name in choices:
            edge = edges[name]
            tile,target = edge["to"].split("_",1)
            check(dst == target and text.count(f"\n\t\t\t{tile}.{src},{tile}.{dst};\n") == 1, "wrong switch")
            old = {w["bit"]:bool(w["value"]) for w in edge["writes"]}
            start = locate((tile if tile != "x2y0" else "x2y1")+"z0")[0]
            predicted = {start+d for d in locations}
            new = compatible(predicted, old, used)
            stats[name] = dict(changed=len(locations), included=len(predicted & old.keys()), added=len(new))
            if new:
                extras[name] = new
                used.update(p for p,_ in new)
    p = next(iter(predicted))
    summary["faults"] = [reject("conflicting use", compatible, {p}, {p:False}, set()),
                         reject("overlapping use", compatible, {p}, {}, {p}),
                         reject("empty word", compatible, set(), {}, set())]
    summary["added"] = sum(map(len,extras.values()))
    with Path("/out/switches.json").open("x") as f:
        json.dump(extras, f)


if __name__ == "__main__":
    result = {}
    try:
        main(result)
    finally:
        print(json.dumps(result, indent=2))
