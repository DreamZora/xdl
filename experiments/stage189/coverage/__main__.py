"""Audit schema 1 timing, without updating or requiring a new production pack."""
import argparse
import json
import os
from pathlib import Path
import sys

from experiments.evidence_output import new_report, save_report
from . import cells, corners, gm_raw, ice, links
from .links import require

SEEDS = (1, 7, 41)
CLOCK = {"CLK", "RCLK", "WCLK"}


def read(path):
    return json.loads(path.read_bytes())


def load(root, device, name, seed):
    report = read(root / "report.json")
    layout = read(root / "layout.json")
    design = read(root / "circuit.json")["cells"]
    sites = [device["sites"][index] for index in layout["sites"]]
    require(report["seed"] == seed and report["status"] == "ok" and
            report["implementation"] == "native" and report["timing"] == "not_verified",
            (name, seed, "not a native schema 1 receipt"))
    require(all(report[key] == device[key] for key in ("part", "package", "revision")) and
            report["data_sha256"]["switches.bin"] == device["switches_sha256"],
            (name, seed, "wrong device or switch data"))
    require(all(c["kind"] == s["kind"] for c, s in zip(design, sites, strict=True)),
            "selected modes do not match the routed circuit")
    identity = {key: report[key] for key in ("revision", "part", "package", "circuit_sha256",
                                              "layout_sha256", "image_sha256")}
    record = dict(case=name, seed=seed, device_sha256=report["data_sha256"]["device.json"],
                  switches_sha256=device["switches_sha256"], **identity)
    return record, report, layout, design, sites


def audit_ice(data, out):
    libraries = {}
    runs = []
    for part, package in ice.PARTS.items():
        device = read(data / f"{part}-{package}" / "device.json")
        library = ice.build(device)
        wrong = dict(device["timing"]["cells"], clock=device["timing"]["cells"]["input"])
        try:
            ice.build(dict(device, timing={"cells": wrong}))
        except ValueError as error:
            require("legacy timing disagrees" in str(error), error)
        else:
            raise ValueError("ordinary input used as global clock")
        require(ice.build(device) == library, "clock data recovery")
        libraries[part] = dict(cells=library, dedicated_clock_ps=ice.clock_segments(part))
        for case in ("counter", "workload"):
            name = part + "/" + case
            for seed in SEEDS:
                record, report, _, design, sites = load(out / name / str(seed) / "native",
                                                        device, name, seed)
                analysis = report["timing_analysis"]
                receivers, clocks = [], []
                for i, cell in enumerate(design):
                    mode = library.get(cell["kind"], {})
                    for pin in sorted(cell["inputs"]):
                        if pin in CLOCK:
                            clocks.append([i, sites[i]["name"], pin])
                        elif cell["kind"] in ("dff", "ram_fall_256x16"):
                            receivers.append([i, sites[i]["name"], pin, mode["setup"].get(pin),
                                              mode["hold"].get(pin)])
                require(all(a["kind"] != "comb" or design[a["cell"]]["kind"] != "clock"
                            or a["delay_ps"] is None for a in analysis["arcs"]), "clock PAD alias")
                paths = []
                for index, path in enumerate(analysis["paths"]):
                    group = path["class"]
                    if group == "constant":
                        continue
                    gaps = []
                    if group in ("clock", "same_clock", "input", "output", "cross_clock"):
                        gaps.append("gio2CtrlBuf")
                    if group == "cross_clock":
                        gaps.append("unrelated clock")
                    if group in ("input", "output", "feedthrough") and path["budget_ps"] is None:
                        gaps.append("I/O window")
                    if group != "clock":
                        gaps.append("uncharacterized minimum fabric interconnect")
                    if not path["capture_rising"] and group != "clock":
                        gaps.append("falling WCLK setup/hold")
                    paths.append([index, path["from"], path["to"], path["to_pin"], gaps])
                fall = [r for r in receivers if None in r[-2:]]
                expected = 41 if case == "workload" and part in ("hx1k", "up5k") else 0
                require(len(fall) == expected and all(r[-2:] == [None, None] for r in fall),
                        (name, seed, "incorrect falling-edge coverage"))
                record.update(receivers=receivers, clocks=clocks, paths=paths,
                              missing_limits=len(fall), signoff="incomplete")
                runs.append(record)
    return dict(runs=runs, libraries=libraries, ordinary_clock_alias="rejected")


def audit_gm(data, out):
    database = Path(os.environ["XUMI_GM_ROOT"])
    sys.path.insert(0, str(database / "gatemate"))
    import chip

    require(chip.get_version() == 1.15, "incorrect speed file version")
    folder = data / "ccgm1a1-fbga324"
    device = read(folder / "device.json")
    require(device["revision"] == "peppercorn-1.15-worst_spd-composite-1", "wrong GM model")
    inputs = [load(out / name / str(seed), device, name, seed)
              for name in ("pulse_count", "masked_bank") for seed in SEEDS]
    tables = {name: chip.get_timings(name) for name in ("best_spd", "worst_spd")}
    for name, table in tables.items():
        cells.verify(table, name)
    raw = gm_raw.read_tables(database, tables)
    edges, ioes = links.switches(folder, device, [inp[2] for inp in inputs], tables["worst_spd"])
    keys = {key for _, step_keys, _, _ in edges.values() for key in step_keys}
    keys.add("glbout_CLK_REF_OUT0_GLB0")
    reversed_entries = {name: {k: v for k, v in cells.reversed_bounds(table).items() if k in keys}
                        for name, table in tables.items()}
    runs = []
    for record, report, layout, design, sites in inputs:
        require(report["constraints"]["clocks"][0]["frequency_hz"] == "10000000",
                "GateMate fixture clock")
        routes = links.trace(layout, sites, design, edges)
        clocks = [i for i, cell in enumerate(design) if cell["kind"] == "clock"]
        require(len(clocks) == 1 and sites[clocks[0]]["pad"] == "IO_SB_A8", "unexpected clock pad")
        record["sites"] = [s["name"] for s in sites]
        record["controls"] = gm_raw.image_controls(
            out / record["case"] / str(record["seed"]) / "image.bit",
            record["case"], report["pins"], design, sites, routes, ioes,
        )
        record["corners"] = {}
        for corner, table in tables.items():
            library = [cells.build(table, site) for site in sites]
            if corner == "worst_spd":
                require(library[clocks[0]]["comb"]["PAD"]["O"] == [4771, 4943],
                        "clock envelope did not include the reversed samples")
            timed = []
            for route in routes:
                window, gaps = links.resolve(route["hops"], edges, table)
                timed.append(dict(route, ps=window, missing=gaps))
            evidence = corners.evaluate(design, library, timed, 100_000)
            require(len(evidence["internal"]) == (4 if record["case"] == "pulse_count" else 11),
                    ("missing internal endpoints", record["case"], record["seed"]))
            require(evidence["summary"]["setup"]["known"] and evidence["summary"]["hold"]["known"],
                    ("no measured internal checks", record["case"], corner))
            require(evidence["missing_steps"].get("IOES"), "IOES was silently assigned a delay")
            record["corners"][corner] = dict(evidence, cells=library, routes=timed)
        runs.append(record)
    # A measured switch on another branch cannot pay for a dangling step.
    structural = next(h for h, (_, _, step, _) in edges.items() if step == 1)
    try:
        links.resolve([structural], edges, tables["worst_spd"])
    except ValueError as error:
        require("unresolved composite" in str(error), error)
    else:
        raise ValueError("dangling structural edge borrowed another sink's delay")
    return dict(runs=runs, source="Peppercorn 1.15", reversed_entries=reversed_entries, raw_timing=raw,
                unmatched_span="rejected")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("family", choices=("ice40", "gatemate"))
    parser.add_argument("report", type=new_report)
    args = parser.parse_args()
    corners.check_witnesses()
    report = audit_gm(args.data, args.out) if args.family == "gatemate" else audit_ice(args.data, args.out)
    report.update(family=args.family, revision=os.environ["GITHUB_SHA"], signoff="not_verified")
    save_report(args.report, json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n")
    print(args.family, len(report["runs"]), "routed designs checked for device timing coverage")


if __name__ == "__main__":
    main()
