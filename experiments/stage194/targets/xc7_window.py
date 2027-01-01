"""Compare an actual xumi-compiled internal window with independent public tables."""

import argparse
import json
from pathlib import Path
import subprocess

from experiments.evidence_output import new_report, save_report
from .common import Audit, check


CLB = "CLBLL_L_X2Y25"
INT = "INT_L_X2Y25"
WITNESS = ("CLBLL_LL_A", "LOGIC_OUTS_L12", "IMUX_L0", "CLBLL_L_A3")


def oracle(audit):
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
    pairs, = [link["wire_pairs"] for link in json.loads(read("xc7a50t/tileconn.json"))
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
    for row in read("segbits_int_l.db").splitlines():
        key, *tokens = row.split()
        _, dst, src = key.split(".")
        if src in signals and dst in imux:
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
    return ports, tables, expected, delay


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
    parser.add_argument("--report", type=new_report, required=True)
    args = parser.parse_args()
    package = json.loads(args.compiled.read_bytes())
    source = Path(__file__).with_name("xc7-window") / "device.toml"
    if package["source"] != source.read_text(encoding="utf-8"):
        raise ValueError("compiled source differs from the checked-in XC7 window")
    audit = Audit()
    ports, reference, paths, delay = oracle(audit)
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
        "native_port": "not_run",
        "image_replay": "not_run",
    }
    save_report(args.report, json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
