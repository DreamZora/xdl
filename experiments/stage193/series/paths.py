"""Recompute the timing of each published layout, including repaired branches."""
from collections import Counter, defaultdict
from functools import cache

from experiments.fabric import audit_timing as timing
from experiments.stage175.native.verify import require
from .driver import read


def toll_paths(cells, drivers, wires, arcs, paths, period):
    """Enumerate the small gate cones, grouping launch ports and DFFs separately."""
    def origin(index):
        cell = cells[index]
        return cell["name"] if cell["kind"] == "input" else cell["kind"]

    @cache
    def cone(net):
        i, pin = drivers[net]
        cell = cells[i]
        if cell["kind"] == "dff":
            return [("dff", arcs[i, "tcq", "CLK", pin])]
        if cell["kind"] in ("clock", "input"):
            return [(origin(i), arcs[i, "comb", "PAD", pin])]
        require(cell["kind"] == "lut", cell)
        if not cell["inputs"]:
            return [("lut", 0)]
        return [(start, timing.add(delay, wires[i, src]["delay_ps"], arcs[i, "comb", src, pin]))
                for src, previous in cell["inputs"].items() for start, delay in cone(previous)]

    expected = defaultdict(list)
    for (i, pin), wire in wires.items():
        output = cells[i]["kind"] == "output"
        if output:
            end = arcs[i, "comb", pin, "PAD"]
        elif cells[i]["kind"] == "dff":
            end = 0 if pin == "CLK" else arcs[i, "setup", pin, "CLK"]
        else:
            continue
        for source, delay in cone(wire["net"]):
            total = timing.add(delay, wire["delay_ps"], end)
            expected[i, pin, source, total is None].append(total)
    for path in paths:
        i, pin = path["to"], path["to_pin"]
        output = cells[i]["kind"] == "output"
        source = origin(path["from"])
        delay = path["delay_ps"]
        group = expected.pop((i, pin, source, delay is None))
        require(delay == (max(group) if delay is not None else None), (path, group))
        if source == "clock":
            kind, status, budget = "clock", "clock_route", None
        elif source == "lut":
            kind, status, budget = "constant", "constant", None
        else:
            external = source != "dff"
            kind = ("feedthrough" if external else "output") if output else (
                "input" if external else "same_clock")
            # Every external endpoint in window.xumt has an independent
            # 100 ps maximum relative to the same rising reference.
            budget = period - 100 * (int(external) + int(output))
            status = "missing_delay" if delay is None else (
                "estimated" if delay <= budget else "negative_slack")
        margin = None if delay is None or budget is None else str(budget - delay)
        require(path["class"] == kind and path["status"] == status and path["slack_ps"] == margin
                and path["budget_ps"] == (None if budget is None else str(budget))
                and path["capture"] == "clk" and path["launch"] == (None if source == "lut" else "clk")
                and path["launch_rising"] and path["capture_rising"], path)
    require(not expected, ("missing physical endpoints", list(expected)))


def audit(folder, data, steps):
    device = read(data / "device.json")
    library = device["timing"]["cells"]
    timing.check_library(device["part"], library)
    layouts = {(edit, arm): read(folder / arm / edit.name / "chip/layout.json")
               for edit in steps if not edit.reject for arm in ("live", "clean")}
    edges = timing.selected_switches(data / "switches.bin", layouts.values(), device)
    results = defaultdict(dict)
    for (edit, arm), layout in layouts.items():
        chip = folder / arm / edit.name / "chip"
        report = read(chip / "report.json")
        analysis = report["timing_analysis"]
        require(analysis["signoff"] == report["timing"] == "not_verified"
                and analysis["hold"] == analysis["clock_skew"] == "not_run", edit)
        clock, = report["constraints"]["clocks"]
        require(clock["port"] == "clk" and clock["period_ns"] == str(edit.period_ps // 1000), clock)
        cells = read(chip / "circuit.json")["cells"]
        sites = [device["sites"][index] for index in layout["sites"]]
        drivers = {net: (i, pin) for i, cell in enumerate(cells) for pin, net in cell["outputs"].items()}
        wires = timing.routes(cells, sites, layout, edges, drivers)
        arcs = timing.cell_arcs(cells, library)
        timing.verify_rows(analysis, wires, arcs, "composite" in device["timing"])
        paths = analysis["paths"]
        if report["top"] == "toll":
            toll_paths(cells, drivers, wires, arcs, paths, edit.period_ps)
        else:
            require(report["top"] == "receipt_meter", report["top"])
            timing.verify_paths(cells, drivers, wires, arcs, analysis, edit.period_ps)
        counts = dict(routes=len(wires), missing_routes=sum(w["delay_ps"] is None for w in wires.values()),
                      arcs=len(arcs), missing_arcs=sum(ps is None for ps in arcs.values()),
                      covered_steps=sum(len(w["covered"]) for w in wires.values()),
                      paths=len(paths), missing_paths=sum(p["delay_ps"] is None for p in paths),
                      negative_slack=sum(p["status"] == "negative_slack" for p in paths),
                      unconstrained=sum(p["status"] == "unconstrained" for p in paths),
                      classes=Counter(p["class"] for p in paths))
        require(counts == analysis["coverage"], (counts, analysis["coverage"]))
        estimates = [p for p in paths if p["class"] == "same_clock" and p["delay_ps"] is not None]
        require(estimates, "no estimated same-clock paths")
        results[edit.name][arm] = dict(period_ps=edit.period_ps, coverage=counts,
                                      worst_complete_same_clock_ps=max(p["delay_ps"] for p in estimates),
                                      minimum_same_clock_slack_ps=min(int(p["slack_ps"]) for p in estimates))
    return results
