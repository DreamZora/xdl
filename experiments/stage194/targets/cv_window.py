"""Check a compiled SX120F clock window against fixed Mistral data."""

import argparse
import json
from pathlib import Path
import subprocess

from experiments.evidence_output import new_report, save_report
from .common import Audit, check
from .cyclone import compressed, route_pattern


SCLK = ("SCLK.015.000.0000", "SCLK.015.000.0001")
B1 = ("SCLKB1.015.018.0000", "SCLKB1.015.018.0006")
B2 = ("SCLKB2.015.018.0002", "SCLKB2.015.018.0008")
HCLK = ("HCLK.000.018.0000", "HCLK.016.018.0000")
MUXES = SCLK + HCLK
HOLE_SOURCE = "RCLK.000.018.0021"


def rows(audit, suffix, nodes):
    prefixes = tuple(name + " " for name in nodes)
    with compressed(audit, "sx120f-" + suffix) as stream:
        return {name: values for name, *values in
                (line.split() for line in stream if line.startswith(prefixes))}


def polarities(audit, nodes):
    # A driver value alone cannot determine a node with programmable inversion.
    variable = audit.read("mistral", "data/sx120f-inv.txt")
    check("programmable inversion", [line for line in variable.splitlines()
                                      if line.partition(" ")[0] in nodes], [])
    drivers = rows(audit, "d", nodes)
    types = {"sclk": "i", "sclkb1_a": "n", "sclkb2_a": "i", "hclk": "i"}
    model = {}
    with compressed(audit, "driver-models") as stream:
        for line in stream:
            fields = line.split(maxsplit=4)
            if fields[:2] == ["7", "85"] and fields[2] in types:
                model[fields[2]] = fields[3]
    check("grade 7 at 85 C", model, types)
    return {name: model[drivers[name][0]] == "i" for name in nodes}


def oracle(audit):
    routes = rows(audit, "r", MUXES + B1 + B2)
    patterns = audit.read("mistral", "libmistral/cv-rpats.cc")
    groups = {}
    coords = []
    for dst in MUXES:
        mode, *sources = routes[dst]
        index, origin = mode.split(":")
        x, y = map(int, origin.split("_"))
        codes, default, positions = route_pattern(patterns, int(index), x, y)
        if dst in SCLK:
            row = 1156 - 86 * SCLK.index(dst)
            check(dst + " CRAM", positions, [(1472 + i, row) for i in range(5)])
        else:
            col = 1472 + 2 * HCLK.index(dst)
            check(dst + " CRAM", positions, [(col, 1630 + i) for i in range(1, 6)] +
                  [(col + 1, 1630 + i) for i in range(6)])
        selections = {}
        for source in sources:
            slot, name = source.split(":")
            selections[name] = codes[int(slot)]
        if dst in HCLK:
            check(dst + " branches", [selections[n] for n in B2], [0x082, 0x006])
        groups[dst] = dict(base=len(coords), width=len(positions), default=default,
                           sources=selections)
        coords.extend(positions)
    check("CRAM addresses", len(set(coords)), 32)
    check("slot gap", groups[SCLK[1]]["sources"][HOLE_SOURCE], 4)
    check("defaults", [groups[d]["default"] for d in MUXES], [16, 16, 544, 544])

    # Reverse source records and forward electrical loads must agree on the taps.
    loads = rows(audit, "l", SCLK + B1 + B2)
    for sector, b1, b2 in zip(SCLK, B1, B2):
        for src, dst in ((sector, b1), (b1, b2)):
            check(dst + " fixed", routes[dst], ["-", "0:" + src])
            check(dst + " load", f"0:{dst}:0" in loads[src][6:], True)
        for dst in HCLK:
            check(dst + " load", f"0:{dst}:0" in loads[b2][6:], True)
    return groups, coords, polarities(audit, MUXES + B1 + B2)


def unpack(package, groups):
    device, graph = package["device"], package["graph"]
    wires = package["bindings"]["wires"]
    check("identity", (device["part"], device["package"]),
          ("sx120f-SCLK-X15Y0-HCLK-Y18-window", "internal-no-pads"))
    check("size", (device["bits"], len(set(wires)), len(device["sites"])), (32, 37, 2))
    inv = {}
    for site in device["sites"]:
        name = site["name"]
        pins = {role: wires[idx] for role, idx in site["pins"].items()}
        check(name, pins, {"I0": SCLK[B1.index(name)], "O": name})
        check(name + " buffer", (site["kind"], site["writes"], site["params"]), ("truth:01", [], []))
        inv[pins["I0"], name] = False

    selectors = {}
    for i, outgoing in enumerate(graph["edges"]):
        for edge in outgoing:
            src, dst = wires[i], wires[edge["to"]]
            check("duplicate arc", (src, dst) in inv, False)
            inv[src, dst] = edge["invert"]
            if dst in B2:
                check(dst + " driver", (src, edge["count"]), (B1[B2.index(dst)], 0))
                continue
            group = groups[dst]
            start, width = edge["start"], group["width"]
            writes = graph["writes"][start:start + edge["count"]]
            first = group["base"]
            check(src + " -> " + dst, sorted(w >> 1 for w in writes), list(range(first, first + width)))
            selectors[src, dst] = sum((w & 1) << ((w >> 1) - first) for w in writes)
    check("switches", (len(inv) - 2, len(selectors)), (58, 56))
    return selectors, inv, sum(1 << bit for bit in device["ones"])


def compare(groups, polarity, codes, inv, defaults):
    total = 0
    for dst, group in groups.items():
        width = group["width"]
        expected = group["sources"]
        for src, code in expected.items():
            check(src + " -> " + dst, codes[src, dst], code)
        connected = {}
        for (src, wire), code in codes.items():
            if wire == dst:
                connected.setdefault(code, []).append(src)
        default = (defaults >> group["base"]) & ((1 << width) - 1)
        check(dst + " default connection", connected.get(default, []), [])
        check(dst + " default", default, group["default"])
        for code in range(1 << width):
            wanted = [name for name, mask in expected.items() if mask == code]
            check(f"{dst} code {code}", connected.get(code, []), wanted)
            total += 1
    for (src, dst), inverted in inv.items():
        check(src + " -> " + dst + " invert", inverted, polarity[dst])
    paths = 0
    for sector, first, second in zip(SCLK, B1, B2):
        for src in groups[sector]["sources"]:
            for output in HCLK:
                inverted = inv[src, sector] ^ inv[sector, first] ^ inv[first, second] ^ inv[second, output]
                check(src + " -> " + output, inverted, True)
                paths += 1
    return total, paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiled", type=Path, required=True)
    parser.add_argument("--xumi", type=Path, help="also deliver the internal selector projection")
    parser.add_argument("--report", type=new_report, required=True)
    args = parser.parse_args()
    package = json.loads(args.compiled.read_bytes())
    if package["source"] != (Path(__file__).with_name("cv-window") / "device.toml").read_text():
        raise ValueError("compiled source differs from the checked-in clock window")
    audit = Audit()
    groups, coords, polarity = oracle(audit)
    codes, inv, defaults = unpack(package, groups)
    wrong = codes.copy()
    wrong[HOLE_SOURCE, SCLK[1]] = 2
    audit.reject(HOLE_SOURCE + " -> " + SCLK[1], 2, compare, groups, polarity, wrong, inv, defaults)
    no_inversion = inv.copy()
    no_inversion[B1[0], B2[0]] = False
    audit.reject(B1[0] + " -> " + B2[0] + " invert", False,
                 compare, groups, polarity, codes, no_inversion, defaults)
    left_selected = (defaults & ~(0x7ff << 10)) | (0x082 << 10)
    audit.reject(HCLK[0] + " default connection", [B2[0]], compare,
                 groups, polarity, codes, inv, left_selected)
    tested, paths = compare(groups, polarity, codes, inv, defaults)
    report = {
        "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "sample": package["device"]["part"],
        "inputs": audit.inputs, "rejected": audit.rejections,
        "cram_xy": coords, "selectors": groups, "driver_inverted": polarity,
        "codes_checked": tested, "inverting_paths": paths,
        "native_port": "not_run", "image_replay": "not_run",
    }
    if args.xumi:
        from .cv_select import exercise
        sample = report["selector_projection"] = {"status": "failed"}
        try:
            exercise(args.xumi, audit, groups, polarity, sample)
            from . import cv_logic
            sample = report["alm_projection"] = {"status": "failed"}
            cv_logic.exercise(args.xumi, args.report.parent / "cv-logic", sample)
            from . import cv_logic_link
            sample = report["h3_projection"] = {"status": "failed"}
            cv_logic_link.exercise(args.xumi, args.report.parent / "cv-logic-link", groups, sample)
        except Exception as exc:
            sample["failure"] = str(exc)
            save_report(args.report, json.dumps(report, indent=2) + "\n")
            raise
    save_report(args.report, json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
