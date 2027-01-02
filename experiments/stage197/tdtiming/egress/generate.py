"""Construct controls using only the earlier PNL and two single-corner SDFs."""
from copy import deepcopy
from pathlib import Path
import tomllib

from frames import check
from measuring import samples
from paths import sdf
from prepare import divider, save


def main():
    placed, corners = samples()
    divider(placed, corners)
    graph = tomllib.loads(Path("/model/board.toml").read_text())
    sites = {s["name"]:s for s in graph["sites"]}
    pad, led = sites["pad"], sites["led"]
    check(pad["mode"] == "receiver_pad" and led["mode"] == "put" and led["pad"] == "23",
          "P23 and its output register")
    wire = led["pins"]["p"]
    check(pad["pins"]["q"] == wire and
          not any(wire in (s["from"], s["to"]) for s in graph["switches"]), "direct driver")
    instance = placed["pad"][0]
    for name, scenario in graph["scenarios"]["corners"].items():
        net, arcs, _ = sdf(Path("/"+name+".sdf").read_text())
        check(net[instance+".opad","led"] == (0,0), "nonzero external connection")
        propagation = arcs[instance+".osclk",instance+".opad"]
        cells = scenario["cells"]
        check(list(propagation) == cells[pad["mode"]]["tcq"]["q"], "SDF owner")
        cells["put"] = dict(comb=dict(p=dict(PAD=dict(included_in_tcq=pad["mode"]))))
    save("included", graph)

    for case, claim in (("wrong", dict(included_in_tcq="receiver_lit")),
                        ("unknown", dict(included_in_tcq="unbound")),
                        ("not_register", dict(included_in_tcq="get")),
                        ("zero", [0, 0])):
        fault = deepcopy(graph)
        for corner in fault["scenarios"]["corners"].values():
            corner["cells"]["put"]["comb"]["p"]["PAD"] = claim
        save(case, fault)

    fault = deepcopy(graph)
    for corner in fault["scenarios"]["corners"].values():
        del corner["cells"]["receiver_pad"]["tcq"]
    save("absent", fault)
    for name, bound, index in (("slow", "min", 0), ("fast", "max", 1)):
        fault = deepcopy(graph)
        tcq = fault["scenarios"]["corners"][name]["cells"]["receiver_pad"]["tcq"]
        tcq["q"] = {bound:tcq["q"][index]}
        save(name+"_only_"+bound, fault)

    # This deliberately changes the topology, not a measurement of a new route.
    graph["wires"].append("tap")
    led["pins"]["p"] = "tap"
    graph["switches"].append({"name":"exit", "from":wire, "to":"tap", "writes":[]})
    for corner in graph["scenarios"]["corners"].values():
        corner["switches"]["exit"] = [11, 19]
    save("detour", graph)


if __name__ == "__main__":
    main()
