"""Compare physical drivers, receivers, switch paths and bytes after removing the observer."""
from copy import deepcopy
import json
from pathlib import Path

import edit
import feedback
from frames import check, parse
import gaps
from joined import part, positions, CASES
import logic
import paths
from pins import at, changes
from prepare import PINS, Q
from projection import frames
from readback import reject
import routes


def ports(pairs, report):
    bindings = {cell["name"]:site["pad"] for cell, site in pairs.values()
                if cell["kind"] in {"input", "clock", "output"}}
    check(bindings == PINS == report["pins"], "top-level pins")
    check(len(pairs) == 56 and sum(c["kind"].startswith("adff_") for c, _ in pairs.values()) == 27,
          "logic count")


def signature(root, pairs, report):
    # Net numbers are local to one proposal. A driver is the site and its
    # actual output terminal; a route belongs to that driver, not a Net ID.
    bindings = report["device_bindings"]
    cells, sinks, drivers = {}, {}, {}
    for name, (cell, site) in pairs.items():
        mode = bindings["modes"][site["mode"]]
        check(cell["kind"] == mode["kind"], "mode mismatch")
        cells[name] = (cell["kind"], cell["params"], site["pins"], site["resources"],
                       cell["name"] if cell["kind"].startswith("adff_") else None)
        for pin, net in cell["outputs"].items():
            check(net not in drivers, "repeated driver")
            drivers[net] = name, mode["ports"][pin]
    for name, (cell, site) in pairs.items():
        for pin, net in cell["inputs"].items():
            role = bindings["modes"][site["mode"]]["ports"][pin]
            check(net in drivers and (name, role) not in sinks, "unconnected input")
            sinks[name, role] = drivers[net]
    wires = bindings["wires"]
    switches = {(s["from"], s["index"]):s for s in bindings["switches"]}
    raw = json.loads((root/"layout.json").read_bytes())["routes"]
    check({int(n) for n in raw} == drivers.keys(), "route coverage")
    selected = {}
    for net, hops in raw.items():
        for start, i in hops:
            edge = switches[start,i]
            check(edge["name"] not in selected, "switch occupied twice")
            selected[edge["name"]] = drivers[int(net)], wires[start], wires[edge["to"]], edge["invert"]
    check(len(selected) == report["switches"], "switch coverage")
    return cells, sinks, selected


def same(expected, actual):
    for label, a, b in zip(("cell placement", "data source", "switch path"), expected, actual, strict=True):
        check(a == b, label)


def baseline(name):
    root = Path("/prior", name, "delivery")
    pairs, image, report = logic.read(root)
    check(len(pairs) == 79 and report["pins"] == PINS | Q, "reference bindings")
    regs = {c["name"]:c for c, _ in pairs.values() if c["name"].startswith("count[")}
    for i in range(23):
        cell, site = pairs.pop(f"q{i}")
        check(site["pad"] == f"q{i}" and site["writes"] == [] and cell["kind"] == "output"
              and cell["inputs"] == {"I":regs[f"count[{i}]"]["outputs"]["Q"]}, "observer")
    return image, report, signature(root, pairs, report)


def damaged(root, pairs, report, expected):
    wrong = deepcopy(pairs)
    pad = wrong["P23"][0]
    pad["inputs"]["D"], pad["inputs"]["EN"] = pad["inputs"]["EN"], pad["inputs"]["D"]
    source = reject("data source", same, expected, signature(root, wrong, report))
    wrong = deepcopy(pairs)
    wrong["led"][1]["pad"] = "50"
    bind = reject("top-level pins", ports, wrong, report)
    same(expected, signature(root, pairs, report))
    ports(pairs, report)
    return [source, bind]


def audit(output):
    profiles, locate = gaps.install()
    table = part("/before/device.toml")
    text = Path("/divider.pnl").read_text()
    previous, _ = paths.analyze(table, text, profiles, locate, True)
    plan, info = paths.extend(table, text, profiles, locate, previous)
    check(info["steps"] == 185 and len(plan["paths"]) == 73 and info["wires"] == 47, "route scope")
    fields = json.loads(Path("/fields.json").read_bytes())
    base = positions(table)
    source = positions(part("/sources.toml")) - base
    pads = {p for rows in json.loads(Path("/pad-fields.json").read_bytes()).values() for p, _ in rows}
    controls = base | source | pads
    check(len(base) == 936 and len(source) == 26 and len(pads) == 18 and len(controls) == 980,
          "control coverage")
    hand, _, _ = feedback.read("hand", locate, fields)
    reference = [c.tables for c in feedback.chain(hand)]
    output.update(revision=Path("/production/revision.txt").read_text().strip(), board="not_run",
                  timing="not_verified", pins=PINS, cases={}, faults={})
    identity = {}
    for name, (key, init, clock, count) in CASES.items():
        sample = Path("/vendor", name)
        check(json.loads((sample/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0, "TD reload")
        actual = parse((sample/"td/design.bit").read_bytes(), "yadan_blink")
        design = (sample/"td/check.pnl").read_text()
        check(design[design.index("Pnl Version:"):] == Path("/reference", name+".pnl").read_text(),
              "changed connections")
        selected, values = routes.decode(plan, actual, profiles, locate)
        points = controls | values.keys()
        check(len(points) == 2927 and len(values) == 1947, "overlapping configuration")
        prior, old_report, expected = baseline(name)
        if name == "base":
            first, vendor = prior, actual
        series = output["cases"][name] = {}
        for label, sites in (("original",102), ("three",79)):
            root = Path("/production", label, name, "delivery")
            pairs, raw, report = logic.read(root)
            check(len(report["device_bindings"]["sites"]) == sites, "device site count")
            check(identity.setdefault(label, report["data_sha256"]) == report["data_sha256"], "package changed")
            check((identity[label] == old_report["data_sha256"]) == (label == "original"), "package identity")
            check(report["disabled_switches"] == old_report["disabled_switches"], "board constraints")
            image = frames(raw)
            check(raw == prior and (name != "restore" or raw == first), "observation bytes")
            check(routes.decode(plan, image, profiles, locate) == (selected, values), "decoded paths")
            check(all(at(image, p) == at(actual, p) for p in points), "TD absolute values")
            delta = changes(image, frames(first))
            check(delta == changes(actual, vendor) and len(delta) == count, "TD payload difference")
            edit.check_row(image, locate("x3y2z1"), key)
            circuit, _ = feedback.project(design, image, locate, fields)
            for lamp in (0, 1):
                check(not feedback.replay(circuit, "count", "xumi$sys$release", reference,
                                          lamp, edit.INTERVAL[key]-1, init), "LED feedback")
            ports(pairs, report)
            same(expected, signature(root, pairs, report))
            check(routes.actual(root, report, pairs, plan, selected) == 47, "physical wires")
            if name == "base":
                output["faults"][label] = damaged(root, pairs, report, expected)
            series[label] = dict(cells=len(pairs), registers=27, switches=report["switches"],
                                 absolute=len(points), changed=len(delta), wrong=0,
                                 states=2*feedback.STATES, clock=clock, key=key, init=init,
                                 mapping=report["mapping"])
    probe = Path("/variants")
    restored = json.loads((probe/"status.json").read_bytes())
    for name, status in restored.items():
        if status["status"] == "delivered":
            root = probe/name/"delivery"
            pairs, raw, report = logic.read(root)
            ports(pairs, report)
            same(baseline("base")[2], signature(root, pairs, report))
            check(raw == first, "compact variant bytes")
    check(restored["restored"]["status"] == "delivered", "recovery")
    output.update(restored=True, variants=restored)


if __name__ == "__main__":
    result = {}
    try:
        audit(result)
    finally:
        print(json.dumps(result, indent=2))
