"""Compare an actual xumi-compiled internal window with independent public tables."""

import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess

from experiments.evidence_output import new_report, save_report
from . import artix
from .common import Audit, check


CLB = "CLBLL_L_X2Y25"
INT = "INT_L_X2Y25"
WITNESS = ("CLBLL_LL_A", "LOGIC_OUTS_L12", "IMUX_L0", "CLBLL_L_A3")
POOL = "xc7a35t_lut6"


def quota(audit, read, grid, package):
    part = artix.part_record(read)
    artix.part_id(part)
    counts = Counter(kind for tile in grid.values() for kind in tile["sites"].values())
    expected = {"SLICEL": 5750, "SLICEM": 2400, "DSP48E1": 120, "RAMBFIFO36E1": 75}
    positions = {kind: counts[kind] for kind in expected}
    check("shared grid", positions, expected)
    check(CLB + " prohibited", grid[CLB]["prohibited_sites"], [])

    # UG474 table 1 and DS180 table 4: only logic LUT6 is used in this window.
    limits = dict(lut6=20800, flip_flops=41600, dsp48e1=90, bram36=50)
    bindings = package["bindings"]
    claims = {s["name"]: s["claims"] for s in bindings["sites"]}

    def compare(pools, charges):
        check("O6 quota", pools, {POOL: limits["lut6"]})
        for site in package["device"]["sites"]:
            name = site["name"]
            occupied = [bindings["resources"][r] for r in site["resources"]]
            check(name + " exclusive", occupied, [name])
            check(name + " claims", charges[name], {POOL: 1})
        for edge in bindings["switches"]:
            check(edge["name"] + " claims", edge["claims"], {})

    grid_budget = {POOL: 4 * (counts["SLICEL"] + counts["SLICEM"])}
    last = "SLICE_X1Y25.D6LUT"
    audit.reject("O6 quota", {}, compare, {}, claims)
    audit.reject("O6 quota", grid_budget, compare, grid_budget, claims)
    audit.reject(last + " claims", {}, compare, bindings["pools"], {**claims, last: {}})
    compare(bindings["pools"], claims)
    return dict(part=artix.PART, idcode=part["idcode"], grid_positions=positions,
                part_limits=limits, window_pools=bindings["pools"], window_claims=claims)


def clock_nodes(audit, read, grid, connections):
    def pairs(a, b, prefix):
        left, right = grid[a], grid[b]
        delta = [right[k] - left[k] for k in ("grid_x", "grid_y")]
        link, = [row for row in connections if row["tile_types"] == [left["type"], right["type"]]
                 and row["grid_deltas"] == delta]
        return {src: dst for src, dst in link["wire_pairs"] if src.startswith(prefix)}

    upper, lower = "LIOI3_X0Y127", "LIOI3_X0Y125"
    clock = "HCLK_IOI3_X1Y130"
    shared = pairs(upper, lower, "IOI_IMUX_RC")
    check("shared RC", shared, {"IOI_IMUX_RC0": "IOI_IMUX_RC2", "IOI_IMUX_RC1": "IOI_IMUX_RC3"})
    taps = {}
    for tile, indices in ((lower, (0, 1)), ("LIOI3_X0Y123", (2, 3))):
        taps[tile] = pairs(clock, tile, "HCLK_IOI_RCLK_IMUX")
        check(tile, taps[tile], {f"HCLK_IOI_RCLK_IMUX{i}": f"IOI_IMUX_RC{i}" for i in indices})

    # One destination wire has aliases in two tiles. An unconditional upstream
    # edge in each tile would connect *different* terminal rows to that wire.
    sources, gaps = artix.ioi_edges(read)
    known = set(sources) - set(gaps["missing_mapping"])
    upper_pins = pairs(upper, "L_TERM_INT_X2Y133", "IOI_BYP")
    lower_pins = pairs(lower, "L_TERM_INT_X2Y132", "IOI_BYP")
    drivers = {}
    for src, dst in shared.items():
        by_alias = {src: "L_TERM_INT_X2Y133." + upper_pins[sources[src]],
                    dst: "L_TERM_INT_X2Y132." + lower_pins[sources[dst]]}

        def upstream(fixed):
            active = {pin for alias, pin in by_alias.items() if alias in fixed}
            check(upper + "." + src + " drivers", len(active), 1)
            return active.pop()

        audit.reject(upper + "." + src + " drivers", 2, upstream, known | {src})
        drivers[src] = upstream(known)
    return dict(shared_between=[upper, lower], shared=shared, known_drivers=drivers,
                clock=clock, taps=taps, **gaps)


def oracle(audit, package):
    def read(path):
        return audit.read("xray", "artix7/" + path)

    grid = json.loads(read("xc7a50t/tilegrid.json"))
    left, right = grid[CLB], grid[INT]
    delta = [right[k] - left[k] for k in ("grid_x", "grid_y")]
    check("grid delta", delta, [1, 0])
    for tile, count in ((left, 36), (right, 28)):
        bits = tile["bits"]["CLB_IO_CLK"]
        check(tile["type"], (bits["baseaddr"], bits["frames"], bits["offset"], bits["words"]),
              ("0x00400100", count, 51, 2))
    connections = json.loads(read("xc7a50t/tileconn.json"))
    pairs, = [link["wire_pairs"] for link in connections
              if link["tile_types"] == [left["type"], right["type"]] and link["grid_deltas"] == delta]
    clb = json.loads(read("tile_type_CLBLL_L.json"))
    logic = {key: bits for key, *bits in map(str.split, read("segbits_clbll_l.db").splitlines())}
    ports, tables = {}, {}
    for site in clb["sites"]:
        x = site["x_coord"]
        check("slice", left["sites"][f"SLICE_X{x}Y25"], "SLICEL")
        for lane, letter in enumerate("ABCD"):
            name = f"SLICE_X{x}Y25.{letter}6LUT"
            pins = site["site_pins"]
            ports[name] = {f"I{i}": pins[letter + str(i + 1)]["wire"] for i in range(6)}
            ports[name]["O"] = pins[letter]["wire"]
            positions = []
            for i in range(64):
                feature = f"CLBLL_L.SLICEL_X{x}.{letter}LUT.INIT[{i:02}]"
                minor = (32, 33, 35, 34)[2 * ((i >> 3) & 1) + (i & 1)] - 6 * x
                index = lane * 16 + 15 - 4 * (i >> 4) - ((i >> 1) & 3)
                check(feature, logic[feature], [f"{minor:02}_{index:02}"])
                positions.append((minor - 20) * 64 + index)
            tables[name] = positions

    # Permanent site edges have no bits. Never make a LUT-thru hint into a wire.
    aliases = dict(pairs)
    pins = {p for cell in ports.values() for p in cell.values()}
    expected = {}
    for row in read("ppips_clbll_l.db").splitlines():
        key, tag = row.split()
        _, dst, src = key.split(".")
        if tag == "always" and (src in pins or dst in pins):
            pip = clb["pips"][f"CLBLL_L.{src}->{dst}"]
            check(key, pip["is_directional"], "1")
            if src in pins:
                expected[src, aliases[dst]] = {}
            else:
                expected[aliases[src], dst] = {}
    check("permanent switches", len(expected), 56)

    signals = {dst for src, dst in expected if src in pins}
    imux = {src for src, dst in expected if dst in pins}
    pips = json.loads(read("tile_type_INT_L.json"))["pips"]
    delay = {}
    selectors = []
    for row in read("segbits_int_l.db").splitlines():
        key, *tokens = row.split()
        _, dst, src = key.split(".")
        if dst not in imux:
            continue
        locations = [artix.address(right["bits"]["CLB_IO_CLK"], token) for token in tokens]
        selectors.append((src, dst, [(far - 0x00400100, 32 * (word - 51) + bit, value)
                                     for far, word, bit, value in locations]))
        if src in signals:
            pip = pips[f"INT_L.{src}->>{dst}"]
            check(key, (pip["is_directional"], pip["can_invert"]), ("1", "0"))
            delay[dst] = pip["src_to_dst"]["delay"]
            writes = {}
            for token in tokens:
                minor, bit = map(int, token.lstrip("!").split("_"))
                writes[64 * (minor - 20) + bit] = int(not token.startswith("!"))
            check(key + " writes", len(writes), 5)
            expected[src, dst] = writes
    check("routed inputs", (len(delay), len(expected)), (48, 104))
    check("IMUX_L0", expected[WITNESS[1:3]], {1: 1, 129: 1, 193: 0, 257: 1, 321: 1})
    limits = quota(audit, read, grid, package)
    clocks = clock_nodes(audit, read, grid, connections)
    return ports, tables, expected, delay, limits, clocks, selectors


def unpack(package, ports):
    device = package["device"]
    check("window identity", (device["part"], device["package"]),
          ("xc7a50t-grid-X2Y25-O6-window", "internal-no-pads"))
    wires = package["bindings"]["wires"]
    check("window size", (len(device["sites"]), device["bits"], len(set(wires))), (8, 1024, 112))
    tables = {}
    for site in device["sites"]:
        name = site["name"]
        check(name + " pins", {k: wires[v] for k, v in site["pins"].items()}, ports[name])
        check(name + " role", (site["kind"], site["pad"], site["writes"]), ("lut", None, []))
        rows = []
        for write, in site["params"]:
            check(name + " active high", write & 1, 1)
            rows.append(write >> 1)
        tables[name] = rows
    graph = package["graph"]
    edges = {}
    for i, outgoing in enumerate(graph["edges"]):
        for edge in outgoing:
            pair = wires[i], wires[edge["to"]]
            check(str(pair) + " inversion", edge["invert"], False)
            start, size = edge["start"], edge["count"]
            writes = graph["writes"][start:start + size]
            check(str(pair) + " duplicate", pair in edges, False)
            edges[pair] = {w >> 1: w & 1 for w in writes}
            check(str(pair) + " write count", len(edges[pair]), size)
    return tables, edges


def compare(tables, edges, reference, paths):
    for name, rows in reference.items():
        check(name + " length", len(tables[name]), len(rows))
        for i, expected in enumerate(rows):
            check(f"{name}[{i}]", tables[name][i], expected)
    for (src, dst), writes in paths.items():
        name = f"{src}->{dst}"
        actual = edges.get((src, dst))
        if actual is None:
            check(name, actual, writes)
        for bit, value in writes.items():
            check(f"{name}[{bit}]", actual.get(bit), value)
        check(name, actual, writes)
    check("compiled switch count", len(edges), len(paths))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiled", type=Path, required=True)
    parser.add_argument("--xumi", type=Path, help="also deliver and decode the 101-word frame projection")
    parser.add_argument("--local-only", action="store_true", help="omit the cross-region replay")
    parser.add_argument("--report", type=new_report, required=True)
    args = parser.parse_args()
    package = json.loads(args.compiled.read_bytes())
    source = Path(__file__).with_name("xc7-window") / "device.toml"
    if package["source"] != source.read_text(encoding="utf-8"):
        raise ValueError("compiled source differs from the checked-in XC7 window")
    audit = Audit()
    ports, reference, paths, delay, limits, clocks, selectors = oracle(audit, package)
    tables, edges = unpack(package, ports)
    first = "SLICE_X0Y25.A6LUT"
    rows = tables[first].copy()
    rows[8], rows[9] = rows[9], rows[8]
    audit.reject(first + "[8]", 911, compare, {**tables, first: rows}, edges, reference, paths)
    pip = WITNESS[1:3]
    wrong = edges.copy()
    wrong[pip] = {**edges[pip], 193: 1}
    audit.reject("LOGIC_OUTS_L12->IMUX_L0[193]", 1, compare, tables, wrong, reference, paths)
    missing = edges.copy()
    del missing[WITNESS[2:]]
    audit.reject("IMUX_L0->CLBLL_L_A3", None, compare, tables, missing, reference, paths)
    compare(tables, edges, reference, paths)
    report = {
        "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "sample": package["device"]["part"],
        "inputs": audit.inputs,
        "rejected": audit.rejections,
        "lut_bits": sum(map(len, tables.values())),
        "switches": len(edges),
        "programmable": sum(bool(writes) for writes in edges.values()),
        "witness": WITNESS,
        "settings": edges[pip],
        "src_to_dst_delay_raw": delay,
        "capacity": limits,
        "clock_nodes": clocks,
        "native_port": "not_run",
        "image_replay": "not_run",
    }
    if args.xumi:
        from .xc7_transfer import exercise
        sample = report["frame_projection"] = {"status": "failed"}
        try:
            exercise(args.xumi, audit, args.report.parent / "xc7-transfer",
                     ports, reference, paths, selectors, sample)
            if not args.local_only:
                from . import xc7_link
                sample = report["cross_region"] = {"status": "failed"}
                xc7_link.exercise(args.xumi, args.report.parent / "xc7-link", sample)
                from . import xc7_storage
                sample = report["storage"] = {"status": "failed"}
                xc7_storage.exercise(args.xumi, args.report.parent / "xc7-storage", sample)
        except Exception as exc:
            sample["failure"] = str(exc)
            save_report(args.report, json.dumps(report, indent=2) + "\n")
            raise
    save_report(args.report, json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
