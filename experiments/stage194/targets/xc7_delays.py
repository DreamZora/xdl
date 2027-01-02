"""Trace Artix-7 pad timing rows from the delivered FDRI, without assuming missing delays."""
import argparse
from collections import Counter
from decimal import Decimal
from functools import cache
import json
from pathlib import Path
import re
import subprocess

from experiments.stage196.harness import emit
from . import artix, xc7_bank as bank, xc7_io as io
from .common import Audit, check


CLB = "CLBLL_L_X2Y25"
RIGHT = "INT_L_X2Y25"
EXPECTED_PS = {
    "K17-A3": [348, 436, 900, 1090], "K17-A5": [274, 345, 713, 858],
    "L17-A3": [392, 490, 1008, 1221], "L17-A5": [318, 399, 821, 989],
    "M19": [241, 502, 1341, 1570], "M18": [287, 558, 1450, 1702],
    "enable": [448, 523, 1214, 1411],
}


def picoseconds(values):
    check("four columns", len(values), 4)
    ps = [Decimal(t) * 1000 for t in values]
    check("integral ps", list(map(int, ps)), ps)
    return list(map(int, ps))


def lut_sdf(text):
    # Project X-Ray makesdf writes fast and slow ranges, not rise/fall pairs.
    unit, = re.findall(r"\(TIMESCALE (\w+)\)", text)
    check("SDF timescale", unit, "1ns")
    cell, = [c for c in text.split("(CELL\n") if "(INSTANCE SLICEL/A6LUT)" in c]
    check("A6LUT type", '(CELLTYPE "LUT6")' in cell, True)
    rows = {}
    for pin in ("A3", "A5"):
        values, = re.findall(r"\(IOPATH " + pin + r" O6 \(([.\d]+)::([.\d]+)\)\(([.\d]+)::([.\d]+)\)\)", cell)
        rows[pin] = picoseconds(values)
        check(pin + " O6 SDF", rows[pin], [45, 56, 100, 124])
    return rows


class Window:
    """Index physical arcs by tile and pin, including fixed and site-internal arcs."""

    def __init__(self, read, grid):
        self.grid = grid
        self.tiles = {}
        self.pips = {}
        self.sites = {}
        self.sdf = lut_sdf(read("timings/CLBLL_L.sdf"))
        self.read = read

    def tile(self, name):
        kind = self.grid[name]["type"]
        if kind not in self.tiles:
            self.tiles[kind] = json.loads(self.read("tile_type_" + kind + ".json"))
            check(name + " type", self.tiles[kind]["tile_type"], kind)
        return self.tiles[kind]

    def pin(self, tile, site, x, y, port, wire):
        data = self.tile(tile)
        slot, = [s for s in data["sites"] if (s["x_coord"], s["y_coord"], s["type"])
                 == (x, y, self.grid[tile]["sites"][site])]
        row = slot["site_pins"][port]
        key = site + "." + port
        check(key + " wire", row["wire"], wire)
        ps = picoseconds(row["delay"])
        if tile == CLB and port in ("A3", "A5"):
            check(port + " pin", ps, [107, 133, 278, 344] if port == "A3" else [33, 42, 91, 112])
        self.sites[key] = dict(tile=tile, wire=wire, ps=ps)
        return key

    def pip(self, tile, src, dst):
        data = self.tile(tile)
        kind = data["tile_type"]
        key = f"{tile}.{src} -> {dst}"
        row, = [data["pips"][code] for arrow in ("->", "->>")
                if (code := kind + "." + src + arrow + dst) in data["pips"]]
        check(key + " direction", (row["src_wire"], row["dst_wire"], row["is_directional"]),
              (src, dst, "1"))
        timing = row["src_to_dst"]
        if row["is_pass_transistor"]:
            check(key + " pass", (row["is_pseudo"], timing["res"], timing["in_cap"]),
                  ("0", "0.000", None))
            check(key + " absent", timing["delay"], None)
            ps = None
        else:
            ps = picoseconds(timing["delay"])
        if tile == CLB and dst == "CLBLL_L_A":
            check(key + " LUT", ps, self.sdf[src.rsplit("_", 1)[1]])
            check(key + " pseudo", row["is_pseudo"], "1")
        self.pips[key] = dict(ps=ps, pseudo=row["is_pseudo"] == "1",
                              pass_transistor=bool(row["is_pass_transistor"]),
                              res=timing["res"], in_cap=timing["in_cap"])
        return key

    def input(self, ball, pin):
        y = 25 if ball == "K17" else 26
        i, local = y % 2, y - 25
        tile = "LIOI3_X0Y25"
        interface = f"IO_INT_INTERFACE_L_X0Y{y}"
        path = [
            self.pin("LIOB33_X0Y25", f"IOB_X0Y{y}", 0, local, "I", f"IOB_IBUF{i}"),
            self.pip(tile, f"LIOI_IBUF{i}", f"LIOI_I{i}"),
            self.pip(tile, f"LIOI_I{i}", f"LIOI_ILOGIC{i}_D"),
            self.pin(tile, f"ILOGIC_X0Y{y}", 0, local, "D", f"LIOI_ILOGIC{i}_D"),
            self.pip(tile, f"LIOI_ILOGIC{i}_D", f"IOI_ILOGIC{i}_O"),
            self.pin(tile, f"ILOGIC_X0Y{y}", 0, local, "O", f"IOI_ILOGIC{i}_O"),
            self.pip(tile, f"IOI_ILOGIC{i}_O", f"IOI_LOGIC_OUTS18_{local}"),
            self.pip(interface, "INT_INTERFACE_LOGIC_OUTS_L_B18", "INT_INTERFACE_LOGIC_OUTS_L18"),
            self.pip(f"INT_L_X0Y{y}", "LOGIC_OUTS_L18", "EE2BEG0"),
        ]
        if y == 26:
            path.append(self.pip("INT_L_X2Y26", "EE2END0", "SL1BEG0"))
        mux = 0 if pin == "A3" else 9
        path.extend([
            self.pip(RIGHT, "EE2END0" if y == 25 else "SL1END0", f"IMUX_L{mux}"),
            self.pip(CLB, f"CLBLL_IMUX{mux}", "CLBLL_L_" + pin),
            self.pin(CLB, "SLICE_X1Y25", 1, 0, pin, "CLBLL_L_" + pin),
            self.pip(CLB, "CLBLL_L_" + pin, "CLBLL_L_A"),
        ])
        return self.segment(ball + "-" + pin, path, 3)

    def output(self, ball, enable):
        y = 27 if ball == "M19" else 28
        i, local = y % 2, y - 27
        switch = f"INT_L_X0Y{y}"
        tile, site = "LIOI3_X0Y27", f"OLOGIC_X0Y{y}"
        if enable:
            mux, src, dst = 15, "T1", "T"
            path = [
                self.pin(switch, f"TIEOFF_X0Y{y}", 0, 0, "HARD0", "GND_WIRE"),
                self.pip(switch, "GND_WIRE", "GFAN1"),
                self.pip(switch, "GFAN1", "IMUX_L15"),
            ]
        else:
            mux, src, dst = 34, "D1", "O"
            path = [
                self.pin(CLB, "SLICE_X1Y25", 1, 0, "A", "CLBLL_L_A"),
                self.pip(CLB, "CLBLL_L_A", "CLBLL_LOGIC_OUTS8"),
                self.pip(RIGHT, "LOGIC_OUTS_L8", "WW2BEG0"),
                self.pip("INT_L_X0Y25", "WW2END0", "NN2BEG1"),
            ]
            if y == 28:
                path.append(self.pip("INT_L_X0Y27", "NN2END1", "NR1BEG1"))
            path.append(self.pip(switch, "NR1END1" if y == 28 else "NN2END1", "IMUX_L34"))
        d, q = f"IOI_OLOGIC{i}_{src}", f"LIOI_OLOGIC{i}_{dst}Q"
        path.extend([
            self.pip(tile, f"IOI_IMUX{mux}_{local}", d),
            self.pin(tile, site, 0, local, src, d),
            self.pip(tile, d, q),
            self.pin(tile, site, 0, local, dst + "Q", q),
            self.pip(tile, q, f"LIOI_{dst}{i}"),
            self.pin("LIOB33_X0Y27", f"IOB_X0Y{y}", 0, local, dst, f"IOB_{dst}{i}"),
        ])
        return self.segment("enable" if enable else ball, path, 1 if enable else 2)

    def segment(self, name, path, gaps):
        values = {key: (self.sites[key] if key in self.sites else self.pips[key])["ps"] for key in path}
        check(name + " unique", len(values), len(path))
        missing = [key for key, row in values.items() if row is None]
        check(name + " missing", len(missing), gaps)
        known = [sum(col) for col in zip(*(row for row in values.values() if row is not None), strict=True)]
        check(name + " known", known, EXPECTED_PS[name])
        return dict(path=path, known_ps=known, missing=missing)

    def crossing(self, ball, driver, load):
        # topology() has already matched every conductor pair against tileconn.
        y = 26 if ball == "L17" else 25
        span, left, right = (("EE2A0", "EE2BEG0", "EE2END0") if ball in ("K17", "L17")
                             else ("WW2A0", "WW2END0", "WW2BEG0"))
        wires = [
            (f"INT_L_X0Y{y}", left), (f"INT_R_X1Y{y}", span),
            (f"INT_INTERFACE_R_X1Y{y}", "INT_INTERFACE_" + span),
            ("CMT_FIFO_R_X7Y33", f"CMT_FIFO_{span}_{y-25}"),
            ("CMT_TOP_R_UPPER_B_X8Y31", f"CMT_TOP_{span}_{y-25}"),
            (f"VBRK_X9Y{y+2}", "VBRK_" + span),
            (f"CLBLL_L_X2Y{y}", "CLBLL_" + span), (f"INT_L_X2Y{y}", right),
        ]
        if span == "WW2A0":
            wires.reverse()
        rows = {tile + "." + wire: self.tile(tile)["wires"][wire] for tile, wire in wires}
        present = [v for v in rows.values() if v is not None]
        check(ball + " RC rows", len(present), 3)
        r, c = [sum(Decimal(row[k]) for row in present) for k in ("res", "cap")]
        check(ball + " RC", [str(r), str(c)], ["647.130", "45.754"])
        # X-Ray divides both raw R and C by 1000. Their product is in ns.
        rd = Decimal(self.pips[driver]["res"])
        cl = Decimal(self.pips[load]["in_cap"])
        contribution = (rd * (c + cl) + r * (c / 2 + cl)) / 1000
        expected = {"K17": "83.16", "L17": "84.47", "data": "84.55"}
        check(ball + " known RC product", str(round(contribution, 2)), expected[ball])
        return dict(wires=rows, driver=driver, load=load, known_pi_ps=str(contribution))


def check_routes(actual, expected):
    for key, want in expected.items():
        check(key + " route", actual[key], want)


def routes(w, decoded):
    legs = {decoded[pin.lower()]: w.input(decoded[pin.lower()], pin) for pin in ("A3", "A5")}
    legs["data"] = w.output(decoded["output"], False)
    legs["enable"] = w.output(decoded["output"], True)
    return legs


def cable(w, legs, name):
    driver, load = {"K17": ("EE2BEG0", "EE2END0"), "L17": ("EE2BEG0", "EE2END0"),
                    "data": ("WW2BEG0", "WW2END0")}[name]
    path = legs[name]["path"]
    src, = [key for key in path if key.endswith(" -> " + driver)]
    dst, = [key for key in path if "." + load + " -> " in key]
    check(name + " buffers", path.index(dst), path.index(src) + 1)
    return w.crossing(name, src, dst)


def faults(audit, w, read, decoded, initial):
    sdf = read("timings/CLBLL_L.sdf")
    audit.reject("SDF timescale", "1ps", lut_sdf, sdf.replace("TIMESCALE 1ns", "TIMESCALE 1ps"))
    wrong = sdf.replace("IOPATH A5 O6 (0.045::", "IOPATH A5 O6 (0.055::")
    audit.reject("A5 O6 SDF", [55, 56, 100, 124], lut_sdf, wrong)

    # Keep the independently decoded routes fixed; only corrupt database copies.
    def replace(row, key, value, field, actual, callback, *args):
        original = row[key]
        row[key] = value
        try:
            audit.reject(field, actual, callback, *args)
        finally:
            row[key] = original

    row = w.tile(CLB)["pips"]["CLBLL_L.CLBLL_IMUX0->CLBLL_L_A3"]
    zeros = ["0.000"] * 4
    replace(row["src_to_dst"], "delay", zeros, CLB + ".CLBLL_IMUX0 -> CLBLL_L_A3 absent",
            zeros, routes, w, decoded)
    pins, = [s["site_pins"] for s in w.tile(CLB)["sites"] if s["x_coord"] == 1]
    replace(pins["A5"], "delay", pins["A3"]["delay"], "A5 pin",
            [107, 133, 278, 344], routes, w, decoded)
    replace(w.tile("VBRK_X9Y27")["wires"], "VBRK_EE2A0", None, "K17 RC rows",
            2, cable, w, initial, "K17")
    # If T1's timing is used instead of D1, the path's known subtotal changes.
    ologic = w.tile("LIOI3_X0Y27")["pips"]
    t = ologic["LIOI3.IOI_OLOGIC1_T1->>LIOI_OLOGIC1_TQ"]["src_to_dst"]
    d = ologic["LIOI3.IOI_OLOGIC1_D1->>LIOI_OLOGIC1_OQ"]["src_to_dst"]
    replace(d, "delay", t["delay"], "M19 known", [491, 574, 1300, 1516], routes, w, decoded)
    restored = routes(w, decoded)
    check("restored records", restored, initial)
    return cable(w, restored, "K17")


def exercise(root, audit, report):
    @cache
    def read(path):
        return audit.read("xray", "artix7/" + path)

    source = json.loads((root / "report.json").read_bytes())
    check("same revision", source["revision"], report["revision"])
    check("source", (source["status"], source["timing"]), ("pass", "not_verified"))
    artix.part_id(artix.part_record(read))
    grid = json.loads(read("xc7a50t/tilegrid.json"))
    topology = io.topology(audit, read, grid)
    check("physical inventory", source["topology"], topology)
    reader = io.Reader(bank.Inventory(bank.addresses(audit)), read, grid)
    w = Window(read, grid)
    checks = report["deliveries"] = {}
    segments = report["segments"] = {}
    spans = report["crossings"] = {}
    labels = ["direct", "restore", "force-swap"]
    labels.extend(a + "-" + q + suffix for a in ("K17", "L17")
                  for q in ("M19", "M18") for suffix in ("", "-changed"))
    for label in labels:
        folder = root / label / "work"
        pads = json.loads((folder / "pins.json").read_bytes())["pins"]
        decoded = reader.decode((folder / "out/image.bit").read_bytes(), pads, label.endswith("-changed"))
        if label == "direct":
            direct = decoded
        swapped = label == "force-swap"
        a3, a5 = ("L17", "K17") if swapped else (pads["a"], pads["b"])
        check_routes(decoded, dict(a3=a3, a5=a5, output=pads["q"]))
        legs = routes(w, decoded)
        refs = {"K17": "K17-" + ("A3" if a3 == "K17" else "A5"),
                "L17": "L17-" + ("A3" if a3 == "L17" else "A5"),
                "data": pads["q"], "enable": pads["q"] + "-enable"}
        for leg, key in refs.items():
            check(key + " segment", segments.setdefault(key, legs[leg]), legs[leg])
            if leg != "enable":
                span = cable(w, legs, leg)
                check(key + " span", spans.setdefault(key, span), span)
        checks[label] = dict(init=decoded["init"], segments=refs)
        if swapped:
            audit.reject("a3 route", "K17", check_routes, direct, dict(a3=a3))
    check("segment count", len(segments), 8)
    check("restored image paths", checks["restore"], checks["direct"])
    check("switch records with LUT arcs", len(w.pips), 43)
    check("site records", len(w.sites), 23)
    missing = sorted(key for key, row in w.pips.items() if row["ps"] is None)
    check("pass inventory", missing, sorted(topology["missing_delays"]))
    check("explicit zero PIPs", sum(v["ps"] == [0]*4 for v in w.pips.values()), 4)
    check("missing by tile", dict(Counter(key.split(".")[0] for key in missing)),
          {"LIOI3_X0Y25": 4, "LIOI3_X0Y27": 4, CLB: 3})
    roles = {"input": [], "logic": [], "data": [], "enable": []}
    for key in missing:
        if key.startswith(CLB):
            roles["logic"].append(key)
        elif key.startswith("LIOI3_X0Y25."):
            roles["input"].append(key)
        else:
            roles["enable" if key.endswith("_T1") else "data"].append(key)
    check("missing by role", {k: len(v) for k, v in roles.items()},
          {"input": 4, "logic": 3, "data": 2, "enable": 2})
    initial = routes(w, direct)
    before = json.dumps((w.pips, w.sites), sort_keys=True)
    restored = faults(audit, w, read, direct, initial)
    check("restored crossing", restored, spans["K17-A3"])
    check("restored rows", json.dumps((w.pips, w.sites), sort_keys=True) == before, True)
    report.update(status="pass", timing="not_verified", board="not_run", part=artix.PART,
                  columns=["fast_min", "fast_max", "slow_min", "slow_max"],
                  missing=roles, pips=w.pips, site_pins=w.sites, sdf_ps=w.sdf)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    audit = Audit()
    report = dict(revision=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                  inputs=audit.inputs, rejections=audit.rejections, status="failed")
    try:
        exercise(args.root, audit, report)
    except Exception as exc:
        report["failure"] = str(exc)
        raise
    finally:
        emit(args.out, report)


if __name__ == "__main__":
    main()
