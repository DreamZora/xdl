"""Replay the 67 control and constant receivers in the actual native delivery."""
from collections import Counter
import json
from pathlib import Path

from fanout import flip
from frames import check, parse
from pins import at
from projection import frames
from readback import reject


def sources(folder):
    report = json.loads((folder/"report.json").read_bytes())
    check(report["implementation"]=="native" and report["board"]=="not_run", "wrong producer")
    data = report["device_bindings"]
    layout = json.loads((folder/"layout.json").read_bytes())
    cells = json.loads((folder/"circuit.json").read_bytes())["cells"]
    signals = {}
    for cell, site in zip(cells,layout["sites"],strict=True):
        binding = data["sites"][site]
        wire = binding["pins"]["p"]
        check(wire not in signals, "electrode conflict")
        signals[wire] = cell
    arcs = {(edge["from"],edge["index"]):edge for edge in data["switches"]}
    routes = {}
    for net, trail in layout["routes"].items():
        for i,index in trail:
            edge = arcs[i,index]
            dst = data["wires"][edge["to"]]
            check(not edge["invert"] and dst not in routes, "inverted or repeated route")
            routes[dst] = data["wires"][i], int(net), edge["writes"]
    return signals, routes


def validate(row, signals, routes, links):
    sink = signals[row["sink"]]
    check(sink["kind"]=="output","unexpected observation")
    net = sink["inputs"]["I"]
    dst = row["sink"]
    visited = []
    for step in row["steps"]:
        check(step["dst"]==dst and dst not in visited, "broken chain")
        src, actual, writes = routes[dst]
        check(src==step["src"] and actual==net, "wrong route")
        if step["owner"]=="control":
            link = links[dst]
            expected = dict(link.get("writes",[]))
            selected = {w["bit"]:int(w["value"]) for w in writes}
            check(src==link["src"] and len(writes)==len(selected) and selected==expected, "control selection")
        visited.append(dst)
        dst = src
    driver = signals[dst]
    kind = "truth:0" if row["group"]=="ground" else "input"
    check(dst==row["root"] and driver["kind"]==kind and driver["outputs"]["O"]==net, "wrong driver")
    return visited


def decode(image, link):
    code = [at(image,p) for p in link["positions"]]
    check(link["codes"].count(code)==1 and code==[v for _,v in link["writes"]], "control readback")
    return len(code)


def main():
    rows = json.loads(Path("/ledger.json").read_bytes())["rows"]
    links = json.loads(Path("/links.json").read_bytes())["links"]
    focus = [row for row in rows if row["kind"] in ("enable","reset") or row["group"]=="ground"]
    check(len(focus)==67, "receiver census")
    pads = [row for row in rows if row["kind"]=="pad" and row["id"].endswith((".rst",".ce"))]
    check(len(pads)==2, "related pad count")
    results = {}
    for name in ("base","restore"):
        folder = Path("/delivery",name)
        signals, routes = sources(folder)
        seen = Counter()
        for row in focus+pads:
            trail = validate(row, signals, routes, links)
            seen.update(trail)
            dst = trail[0]
            altered = routes | {dst:("different",*routes[dst][1:])}
            reject("wrong route", validate, row, signals, altered, links)
        check(links.keys()<=seen.keys() and len(links)==37, "unused control")
        raw = (folder/"image.bit").read_bytes()
        if name=="base":
            original = raw
            results["branches"] = dict(receivers=len(focus), related_pads=len(pads), visits=sum(seen.values()),
                                       conductors=len(seen), shared=sum(v>1 for v in seen.values()))
        else:
            check(raw==original, "restoration")
    measured = parse(Path("/target.bit").read_bytes(),"yadan_monitor")
    image = frames(raw)
    position_set = set()
    faults = 0
    for link in links.values():
        if link.get("fixed"):
            continue
        check(decode(measured,link)==decode(image,link), "extent")
        check(position_set.isdisjoint(link["positions"]), "overlap")
        position_set.update(link["positions"])
        reject("control readback", decode, flip(raw,link["positions"][0]), link)
        faults += 1
    check(len(position_set)==128 and faults==17, "code scope")
    results.update(checked=len(position_set), frames=len(image), wrong_routes=len(focus+pads),
                   crc_valid_mutations=faults, restored=True)
    print(json.dumps(results,indent=2))


if __name__=="__main__":
    main()
