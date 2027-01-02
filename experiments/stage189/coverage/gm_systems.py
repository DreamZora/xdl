"""Measure propagated GateMate system paths; bound, but never fill, missing IOES delays."""
import argparse
import json
import os
from collections import defaultdict
from pathlib import Path
import sys

from experiments.evidence_output import new_report, save_report
from . import cells, corners, gm_clock, gm_raw, links
from .__main__ import SEEDS, load, read
from .links import require

PERIOD = 100_000
INPUT = (50, 100)
OUTPUT = (0, 100)


def projects(root, device):
    summary = read(root / "summary.json")
    require(summary["family"] == "gatemate" and summary["board"] == "not_run"
            and summary["counts"] == dict(replayed=14, rejected=18, fault_detected=2),
            "requires the completed GateMate replay")
    for case in ("toll", "alarm"):
        for seed in SEEDS:
            for variant in ("default", "hand"):
                key = f"{case}-2/{seed}/{variant}"
                path = root / key / "chip"
                result = summary["cases"][key]
                record, report, layout, design, sites = load(path, device, case, seed)
                require(result["status"] == "replayed" and result["cycles"] == 187
                        and result["observations"] == 373
                        and result["last_effect"]["cycle"] == (183 if case == "toll" else 182)
                        and result["graph"]["image_sha256"] == report["image_sha256"],
                        (key, "missing behavior or image evidence"))
                require(report["top"] == case and report["config"] == (None if variant == "default" else "hand"),
                        (key, "wrong specialization"))
                plan = report["constraints"]
                clock, = plan["clocks"]
                require((clock["port"], clock["period_ns"], clock["rise_ns"], clock["fall_ns"])
                        == ("clk", "100", "0", "50") and not plan["exceptions"], (key, "clock"))
                budgets = plan["io_budgets"]
                require(len(budgets) == 8, (key, "I/O count"))
                for direction, ports, minimum in (
                        ("input", dict(rst=1, data=1, valid=1, go=1), "1/20"),
                        ("output", dict(ready=1, pending=1, tag=1, total=2), "0")):
                    rows = [r for r in budgets if r["direction"] == direction]
                    require({r["port"]: r["width"] for r in rows} == ports
                            and all((r["edge"], r["clock"], r["min_ns"], r["max_ns"])
                                    == ("rising", "clk", minimum, "1/10") for r in rows),
                            (key, direction, "I/O window"))
                record.update(variant=variant, sites=[site["name"] for site in sites])
                yield record, report, layout, design, sites, path


def input_subtotal(route, tap, table, edges):
    # resolve() has already checked that every structural step has a local
    # owner. Only the first, decoded IOES selection may lack characterization.
    hops = route["hops"]
    require(route["ps"] is None and route["missing"] == [[hops[0], "IOES"]], route)
    names = ["del_IBF", f'io_sel_GPIO_IN_IN{tap["iosel"]}']
    for hop in hops[1:]:
        names.extend(edges[hop][1])
    delays = [cells.bounds(table, name) for name in names]
    require(None not in delays, ("incomplete non-IOES subtotal", names))
    return [sum(side) for side in zip(*delays, strict=True)]


def aperture(capture, known, setup, hold):
    lower = capture[1] + hold - known[0] - INPUT[0]
    upper = PERIOD + capture[0] - setup - known[1] - INPUT[1]
    # Invert the constraint and check each boundary against absolute pin events.
    # The limits need not themselves constitute a feasible delay interval.
    for delta in (0, 1):
        candidate = [known[0] + lower - delta, known[1] + upper + delta]
        require(corners.margins(PERIOD, INPUT, capture, candidate, setup, hold) == (-delta, -delta),
                "incorrect IOES budget")
    return lower, upper


def io_paths(case, design, library, routes, clocks, taps, table, edges, feedback=None):
    by_pin = {(r["to"], r["to_pin"]): i for i, r in enumerate(routes)}
    inputs = {tap["route"]: tap for tap in taps}
    branches = set(feedback["branches"]) if feedback else set()
    for i in branches:
        route = routes[i]
        require(design[route["from"]]["kind"] == "dff" and route["ps"] is None
                and route["missing"] == [[feedback["hop"], "IOES"]], ("feedback route", i))
    require(inputs.keys() | branches == {i for i, r in enumerate(routes) if r["missing"]},
            "unlisted delay gap")
    partial = {i: input_subtotal(routes[i], tap, table, edges) for i, tap in inputs.items()}

    def walk(index, pin, tail, downstream):
        step = by_pin[index, pin]
        require(step not in downstream, "combinational cycle")
        route = routes[step]
        path = (step, *downstream)
        src, out = route["from"], route["from_pin"]
        cell = design[src]
        if cell["kind"] == "input":
            yield src, corners.series(partial[step], tail), path
        else:
            onward = corners.series(route["ps"], tail)
            if cell["kind"] == "dff":
                yield src, corners.series(library[src]["tcq"][out], onward), path
            else:
                require(cell["kind"] == "lut", ("unknown source", cell))
                for port in cell["inputs"]:
                    arc = library[src]["comb"][port][out]
                    yield from walk(src, port, corners.series(arc, onward), path)

    groups, witnesses, outputs = set(), defaultdict(list), []
    missing = []
    for sink, cell in enumerate(design):
        model = library[sink]
        output = cell["kind"] == "output"
        if output:
            pin, capture, tail = "I", (0, 0), model["comb"]["I"]["PAD"]
            setup, hold = OUTPUT[1], -OUTPUT[0]
        elif cell["kind"] == "dff":
            pin, capture, tail = "D", clocks[sink], (0, 0)
            setup, hold = model["setup"][pin], model["hold"][pin]
        else:
            continue
        launched = []
        for src, data, path in walk(sink, pin, tail, ()):
            if src in clocks:
                if data is None:
                    missing.append((src, sink, path))
                if output:
                    late, early = corners.margins(PERIOD, clocks[src], capture, data, setup, hold)
                    launched.append(dict(source=src, routes=path, setup_ps=late, hold_ps=early))
                continue
            if output:
                require((design[src]["name"], cell["name"]) == ("go", "ready"), "unexpected feedthrough")
            groups.add((src, sink, "feedthrough" if output else "input"))
            low, high = aperture(capture, data, setup, hold)
            bit = inputs[path[0]]["bit"]
            witnesses[bit].append(dict(source=src, to=sink, routes=path, known_data_ps=data,
                                       minimum_required_ps=low, maximum_allowed_ps=high))
        if output:
            require(launched, ("no register to pad path", sink))
            outputs.append(dict(to=sink, to_pin=pin, paths=launched,
                                setup_ps=min((p["setup_ps"] for p in launched if p["setup_ps"] is not None),
                                             default=None),
                                hold_ps=min((p["hold_ps"] for p in launched if p["hold_ps"] is not None),
                                            default=None)))
    expected = [(p["from"], p["to"], tuple(p["routes"])) for p in feedback["paths"]] if feedback else []
    require(sorted(missing) == sorted(expected), ("unexpected register gaps", missing, expected))
    require(len(outputs) == 5 and sum(kind == "feedthrough" for _, _, kind in groups) == 1
            and len(groups) == (12 if case == "toll" else 16), ("unexpected endpoint inventory", groups))
    require({p["routes"][0] for paths in witnesses.values() for p in paths} == inputs.keys(),
            "unused IOES selection")
    limits = [dict(bit=bit, paths=paths,
                   minimum_required_ps=max(p["minimum_required_ps"] for p in paths),
                   maximum_allowed_ps=min(p["maximum_allowed_ps"] for p in paths))
              for bit, paths in sorted(witnesses.items())]
    return dict(outputs=outputs, missing_io=sorted(groups), ioes_conditions=limits,
                pulse_requirement_ceiling_ps={i: PERIOD // 2 + early - late
                                              for i, (early, late) in clocks.items()})


def measure(record, report, layout, design, sites, path, edges, ioes, tables, *, feedback=None):
    routes = links.trace(layout, sites, design, edges)
    controls = gm_raw.image_controls(path / "image.bit", record["case"], report["pins"],
                                     design, sites, routes, ioes)
    controls["external_window_ps"] = dict(input=INPUT, output=OUTPUT, period=PERIOD)
    record.update(controls=controls, corners={})
    for corner, table in tables.items():
        library = [cells.build(table, site) for site in sites]
        timed = []
        for route in routes:
            window, gaps = links.resolve(route["hops"], edges, table)
            timed.append(dict(route, ps=window, missing=gaps))
        evidence = corners.evaluate(design, library, timed, PERIOD)
        clocks = evidence["clock_insertions_ps"]
        gaps = {p["to"] for p in feedback["paths"] if p["class"] == "same_clock"} if feedback else set()
        require(len(clocks) == len(evidence["internal"]) == 4 and all(clocks.values())
                and all(r["known"] == 4 and r["missing"] == len(gaps) for r in evidence["summary"].values())
                and all({r["to"] for r in evidence["internal"] if r["missing_" + check]} == gaps
                        for check in ("setup", "hold")),
                (path, corner, "missing register paths"))
        extra = io_paths(record["case"], design, library, timed, clocks,
                         controls["input_taps"], table, edges, feedback)
        record["corners"][corner] = dict(evidence, cells=library, routes=timed, **extra)


def audit(data, root):
    sys.path.insert(0, str(Path(os.environ["XUMI_GM_ROOT"]) / "gatemate"))
    import chip

    require(aperture((5, 20), (11, 49), 12, -1) == (-42, 99_844), "aperture witness")
    folder = data / "ccgm1a1-fbga324"
    device = read(folder / "device.json")
    require(device["revision"] == "peppercorn-1.15-worst_spd-composite-1", "wrong GM model")
    tables = {name: chip.get_timings(name) for name in ("best_spd", "worst_spd")}
    for name, table in tables.items():
        cells.verify(table, name)
    pickups = gm_clock.check(tables)
    deliveries = list(projects(root, device))
    edges, ioes = links.switches(folder, device, [row[2] for row in deliveries], tables["worst_spd"])
    runs = []
    for record, report, layout, design, sites, path in deliveries:
        measure(record, report, layout, design, sites, path, edges, ioes, tables)
        runs.append(record)
    return dict(scope="systems195", family="gatemate", source="Peppercorn 1.15", clock_pickups=pickups,
                revision=os.environ["GITHUB_SHA"], runs=runs, signoff="not_verified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("root", type=Path)
    parser.add_argument("report", type=new_report)
    args = parser.parse_args()
    report = audit(args.data, args.root)
    save_report(args.report, json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n")
    print(len(report["runs"]), "GateMate system images, IOES and pulse requirements remain incomplete")


if __name__ == "__main__":
    main()
