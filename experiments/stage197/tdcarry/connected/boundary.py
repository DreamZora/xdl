"""Calibrated input, output and shared clock controls for the fixed pad set."""
import json
from pathlib import Path

from frames import check
from whole import index


def calibrated():
    fixed = json.loads(Path("/fixed.json").read_text())
    pad = json.loads(Path("/output.json").read_text())
    check({name:len(pairs) for name,pairs in fixed["sites"].items()} == {"clk":2, "key_n":2},
          "input controls")
    check({name:len(pairs) for name,pairs in fixed["switches"].items()} == {"global_in":1, "global_mux":3},
          "clock controls")
    check(len(fixed["config"]) == 2, "persistence controls")
    check({name:len(pairs) for name,pairs in pad.items()} == {"P23":4, "led":6}, "output controls")
    inputs = fixed["sites"] | fixed["switches"] | {"persistent_control": fixed["config"]}
    levels = {}
    for owners, count in ((inputs, 10), (pad, 6)):
        part = {p:v for pairs in owners.values() for p,v in pairs}
        check(len(part) == 10 and sum(part.values()) == count and levels.keys().isdisjoint(part),
              "independent boundary fields")
        levels.update(part)
    return fixed, pad, levels


def persistence(clock, pairs):
    members = [dict(site="clk", **clock["writes"][0])]
    members.extend(dict(resource="persistent_control", bit=p, value=bool(v)) for p,v in pairs)
    return dict(name="persistent_pins", triggers=["clk"], members=members)


def connect(graph):
    fixed, pad, _ = calibrated()
    sites = index(graph["sites"])
    for owner, pairs in (fixed["sites"] | pad).items():
        sites[owner]["writes"].extend(dict(bit=p, value=bool(v)) for p,v in pairs)
    graph["resources"].append("persistent_control")
    graph["groups"].append(persistence(sites["clk"], fixed["config"]))
    # The two controls are upstream of both clock tracks, not duplicated per track.
    start = sites["clk"]["pins"]["p"]
    check(start == "source" and {s["name"] for s in graph["switches"] if s["from"] == start} ==
          {"spine0", "spine3"}, "original clock root")
    graph["wires"].extend(["clock_pad_out", "clock_global"])
    sites["clk"]["pins"]["p"] = "clock_pad_out"
    for name, src, dst in (("global_in", "clock_pad_out", "clock_global"),
                           ("global_mux", "clock_global", start)):
        settings = [dict(bit=p, value=bool(v)) for p,v in fixed["switches"][name]]
        graph["switches"].append({"name":name, "from":src, "to":dst, "writes":settings})


def scoped(graph, selected, used):
    fixed, pad, levels = calibrated()
    check(fixed["switches"].keys() <= used, "missing clock entrance")
    for owners, records in ((fixed["sites"] | pad, index(selected)),
                            (fixed["switches"], index(graph["switches"]))):
        for owner, pairs in owners.items():
            active = {w["bit"]:w["value"] for w in records[owner]["writes"]}
            check(all(active[p] == v for p,v in pairs), "control on wrong owner")
    return levels


def paths(root):
    layout = json.loads((root/"layout.json").read_bytes())
    bindings = json.loads((root/"report.json").read_bytes())["device_bindings"]
    edges = {(s["from"],s["index"]):s["name"] for s in bindings["switches"]}
    return layout["sites"], {net:{edges[tuple(hop)] for hop in path} for net,path in layout["routes"].items()}


def compare(previous, current):
    before, original = paths(previous)
    after, routes = paths(current)
    check(before == after, "placement changed")
    clocks = [net for net,path in original.items() if {"spine0","spine3"} & path]
    check(len(clocks) == 1, "clock net")
    original[clocks[0]].update(("global_in","global_mux"))
    check(original == routes, "changed prior route")
