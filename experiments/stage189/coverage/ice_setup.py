"""Rebuild same-edge setup witnesses for the two HX8K stage 195 systems."""
from .links import require


def skew_budget(period, elapsed, skew):
    return period - elapsed - skew


def budgets(cells, report, library, period_ps, skew_ps):
    """Use audited route maxima and independent cell arcs, not reported path totals."""
    timing = report["timing_analysis"]
    drivers = {net: (i, pin) for i, c in enumerate(cells) for pin, net in c["outputs"].items()}
    loads = {(i, pin): net for i, c in enumerate(cells) for pin, net in c["inputs"].items()}
    routes = {}
    for index, row in enumerate(timing["routes"]):
        key = row["to"], row["to_pin"]
        net = row["net"]
        require(key not in routes and loads.get(key) == net and
                drivers.get(net) == (row["from"], row["from_pin"]), ("route binding", index, key))
        routes[key] = index
    require(routes.keys() == loads.keys(), ("route coverage", loads.keys() - routes.keys()))

    arcs = {(a["cell"], a["kind"], a["from"], a["to"]): i for i, a in enumerate(timing["arcs"])}
    require(len(arcs) == len(timing["arcs"]), "duplicate timing arc")

    def arc(key, ps):
        require(key in arcs and ps is not None and timing["arcs"][arcs[key]]["delay_ps"] == ps,
                ("cell arc", key, ps))
        return arcs[key]

    def late(table, pin):
        bounds = table.get(pin)
        require(bounds and len(bounds) == 2 and type(bounds[1]) is int and bounds[1] > 0,
                ("missing cell delay", pin))
        return bounds[1]

    def cone(sink, pin, tail):
        # Walk backwards from D. The route to a different sink of this net
        # can have a different delay, even when the two paths share a trunk.
        step = routes[sink, pin]
        require(step not in tail, ("cyclic data cone", sink, pin))
        route = timing["routes"][step]
        src, output = drivers[loads[sink, pin]]
        cell = cells[src]
        if cell["kind"] == "input":
            return
        wire = route.get("delay_ps")
        require(type(wire) is int and wire > 0 and not route["missing"], ("route delay", step))
        hops = (step, *tail)
        if cell["kind"] == "dff":
            tcq = late(library["dff"]["tcq"], output)
            start = arc((src, "tcq", "CLK", output), tcq)
            yield src, tcq + wire, hops, (start,)
            return
        require(cell["kind"] == "lut", ("unexpected driver", src))
        for port in cell["inputs"]:
            delay = late(library["lut"]["comb"].get(port, {}), output)
            logic = arc((src, "comb", port, output), delay)
            for launch, ps, trace, chain in cone(src, port, hops):
                yield launch, ps + delay + wire, trace, (*chain, logic)

    registers = [i for i, c in enumerate(cells) if c["kind"] == "dff"]
    paths = [p for p in timing["paths"] if p["class"] == "same_clock"]
    require(len(registers) == len(paths) == 4 and {p["to"] for p in paths} == set(registers),
            "same_clock endpoints")
    clocks = [i for i, c in enumerate(cells) if c["kind"] == "clock"]
    require(len(clocks) == 1 and cells[clocks[0]]["name"] == "clk" and
            all(drivers[loads[i, "CLK"]] == (clocks[0], "O") for i in registers) and
            not any(p["class"] == "cross_clock" for p in timing["paths"]), "same_clock source")

    result = []
    for path in sorted(paths, key=lambda p: p["to"]):
        sink = path["to"]
        require(path["launch"] == path["capture"] == "clk" and path["launch_rising"] is True and
                path["capture_rising"] is True and path["to_pin"] == "D", ("same_clock edge", sink))
        setup = library["dff"]["setup"].get("D")
        end = arc((sink, "setup", "D", "CLK"), setup)
        branches = list(cone(sink, "D", ()))
        require(branches, ("no register launch", sink))
        latest = max(ps for _, ps, _, _ in branches)
        # Accept any tied maximum, but only with its own ordered arcs and routes.
        require(any(ps == latest and launch == path["from"] and list(hops) == path["routes"]
                    and [*chain, end] == path["arcs"] for launch, ps, hops, chain in branches),
                ("critical witness", sink))
        delay = latest + setup
        ideal = period_ps - delay
        require(path["delay_ps"] == delay and path["budget_ps"] == str(period_ps)
                and path["slack_ps"] == str(ideal)
                and path["status"] == ("negative_slack" if ideal < 0 else "estimated"),
                ("ideal slack", sink, delay, ideal))
        result.append({"from": path["from"], "to": sink, "routes": path["routes"], "arcs": path["arcs"],
                       "delay_ps": delay, "ideal_ps": ideal,
                       "budgeted_ps": skew_budget(period_ps, delay, skew_ps),
                       "internal_paths": len(branches)})
    return result
