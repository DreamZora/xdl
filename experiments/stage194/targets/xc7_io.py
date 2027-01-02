"""Check complete XC7A35T FDRI transfers from physical balls, not placement reports."""
import argparse
import csv
import json
from collections import Counter
from functools import cache
from itertools import product
from pathlib import Path
import subprocess

from experiments.evidence import ROOT, read_bytes
from experiments.stage196.harness import Kit, PACK, SOURCE, emit
from experiments.through197.kits.models import check_bundle
from . import artix, xc7_bank as bank
from .common import Audit, check
from .xc7_combined import toggle
from .xc7_transfer import WORDS, ecc


HERE = Path(__file__).with_name("xc7-io")
TOP = "qualify.xum"
LOGIC = "SLICE_X1Y25.A6LUT"
BASELINE = "944fff3064e48f841b178404edd91c60bc7a6bd6c05288b31be9c81f1c911d63"
PRIOR = (2, 4, 0, 1, 3, 5)
NATURAL = tuple(range(6))
ROWS = {25: "K17", 26: "L17", 27: "M19", 28: "M18"}
SOURCE_PIN = {"EE2END0": "K17", "SL1END0": "L17"}
DRIVE = "LVCMOS33_LVTTL.DRIVE.I4"
SLOW = "LVCMOS12_LVCMOS15_LVCMOS18_LVCMOS25_LVCMOS33_LVTTL_SSTL135_SSTL15.SLEW.SLOW"
IN_ONLY = "LVCMOS12_LVCMOS15_LVCMOS18_LVCMOS25_LVCMOS33_LVDS_25_LVTTL_SSTL135_SSTL15_TMDS_33.IN_ONLY"


def topology(audit, read, grid):
    package = {p["pin"]: p for p in csv.DictReader(read("xc7a35tcpg236-1/package_pins.csv").splitlines())}
    links = json.loads(read("xc7a50t/tileconn.json"))
    balls = {}
    pips = {}
    aliases = set()

    @cache
    def tile(kind):
        data = json.loads(read("tile_type_" + kind + ".json"))
        check(kind + " type", data["tile_type"], kind)
        return data

    @cache
    def fixed(kind):
        return dict(row.split() for row in read("ppips_" + kind.lower() + ".db").splitlines())

    def site(name, physical, kind, x, y, ports):
        entry = grid[name]
        check(physical + " site", entry["sites"][physical], kind)
        check(physical + " prohibited", physical in entry["prohibited_sites"], False)
        slot, = [s for s in tile(entry["type"])["sites"]
                 if (s["type"], s["x_coord"], s["y_coord"]) == (kind, x, y)]
        for pin, wire in ports.items():
            check(f"{physical}.{pin}", slot["site_pins"][pin]["wire"], wire)

    def alias(a, source, b, sink):
        # A wire pair is one conductor. The table can list either end first,
        # notably for the two successive coordinate steps of NN2.
        left, right = grid[a], grid[b]
        count = 0
        for u, v, x, y in ((left, right, source, sink), (right, left, sink, source)):
            delta = [v[k] - u[k] for k in ("grid_x", "grid_y")]
            for row in links:
                if row["tile_types"] == [u["type"], v["type"]] and row["grid_deltas"] == delta:
                    count += row["wire_pairs"].count([x, y])
        check(f"{a}.{source} = {b}.{sink}", count, 1)
        aliases.add((a, source, b, sink))

    def pip(name, source, sink, *, mode="fixed"):
        kind = grid[name]["type"]
        key = f"{name}.{source} -> {sink}"
        # The arrow spelling alone does not say whether the PIP is fixed.
        entries = tile(kind)["pips"]
        record, = [entries[code] for arrow in ("->", "->>")
                   if (code := f"{kind}.{source}{arrow}{sink}") in entries]
        check(key, [record[k] for k in ("src_wire", "dst_wire", "is_directional", "can_invert", "is_pseudo")],
              [source, sink, "1", "0", "1" if mode == "pseudo" else "0"])
        tag = fixed(kind).get(f"{kind}.{sink}.{source}")
        # Both OLOGIC paths are marked 'always' but are site pseudo-PIPs:
        # their OMUX/TQ mode and polarity must still be checked in the image.
        expected = "always" if mode == "fixed" or (mode == "pseudo" and "OLOGIC" in source) else None
        check(key + " tag", tag, expected)
        pips[key] = (mode, record["src_to_dst"]["delay"])

    def selector(y, col, source, sink):
        pip(f"INT_L_X{col}Y{y}", source, sink, mode="selector")

    def cross(y, span, first, last):
        # The wire's name changes at the INT_R and CLBLL_L boundaries.
        i = y - 25
        path = [(f"INT_L_X0Y{y}", first), (f"INT_R_X1Y{y}", span),
                (f"INT_INTERFACE_R_X1Y{y}", "INT_INTERFACE_" + span),
                ("CMT_FIFO_R_X7Y33", f"CMT_FIFO_{span}_{i}"),
                ("CMT_TOP_R_UPPER_B_X8Y31", f"CMT_TOP_{span}_{i}"),
                (f"VBRK_X9Y{y+2}", "VBRK_" + span),
                (f"CLBLL_L_X2Y{y}", "CLBLL_" + span), (f"INT_L_X2Y{y}", last)]
        for a, b in zip(path, path[1:]):
            alias(*a, *b)

    def placement(ball, row, expected):
        check(ball + " site", row["site"], expected)

    audit.reject("K17 site", "IOB_X0Y26", placement, "K17",
                 dict(package["K17"], site=package["L17"]["site"]), "IOB_X0Y25")
    audit.reject("LIOB33_X0Y25.IOB_IBUF1 = LIOI3_X0Y25.LIOI_IBUF0", 0, alias,
                 "LIOB33_X0Y25", "IOB_IBUF1", "LIOI3_X0Y25", "LIOI_IBUF0")
    for y, ball in enumerate(("K17", "L17", "M19", "M18"), 25):
        local = (y - 25) % 2
        i, bottom = 1 - local, y - local
        pad, io = f"LIOB33_X0Y{bottom}", f"LIOI3_X0Y{bottom}"
        term, interface = f"L_TERM_INT_X2Y{y+2}", f"IO_INT_INTERFACE_L_X0Y{y}"
        switch = f"INT_L_X0Y{y}"
        row = package[ball]
        physical = f"IOB_X0Y{y}"
        placement(ball, row, physical)
        check(ball + " package", (row["bank"], row["tile"], row["pin_function"]),
              ("14", pad, grid[pad]["pin_functions"][physical]))
        for name in (pad, io, term, interface, switch):
            check(name + " type", grid[name]["type"], name.rsplit("_X", 1)[0])
        site(pad, physical, ("IOB33S", "IOB33M")[local], 0, local,
             {"I": f"IOB_IBUF{i}", "O": f"IOB_O{i}", "T": f"IOB_T{i}"})
        balls[ball] = dict(site=physical, tile=pad, bank=14, local_y=local, feature_y=i)
        if y <= 26:
            site(io, f"ILOGIC_X0Y{y}", "ILOGICE3", 0, local,
                 {"D": f"LIOI_ILOGIC{i}_D", "O": f"IOI_ILOGIC{i}_O"})
            alias(pad, f"IOB_IBUF{i}", io, f"LIOI_IBUF{i}")
            pip(io, f"LIOI_IBUF{i}", f"LIOI_I{i}")
            pip(io, f"LIOI_I{i}", f"LIOI_ILOGIC{i}_D")
            pip(io, f"LIOI_ILOGIC{i}_D", f"IOI_ILOGIC{i}_O", mode="pseudo")
            pip(io, f"IOI_ILOGIC{i}_O", f"IOI_LOGIC_OUTS18_{local}")
            alias(io, f"IOI_LOGIC_OUTS18_{local}", term, "TERM_INT_LOGIC_OUTS_L_B18")
            alias(term, "TERM_INT_LOGIC_OUTS_L_B18", interface, "INT_INTERFACE_LOGIC_OUTS_L_B18")
            pip(interface, "INT_INTERFACE_LOGIC_OUTS_L_B18", "INT_INTERFACE_LOGIC_OUTS_L18")
            alias(interface, "INT_INTERFACE_LOGIC_OUTS_L18", switch, "LOGIC_OUTS_L18")
            selector(y, 0, "LOGIC_OUTS_L18", "EE2BEG0")
            cross(y, "EE2A0", "EE2BEG0", "EE2END0")
        else:
            site(io, f"OLOGIC_X0Y{y}", "OLOGICE3", 0, local,
                 {p: f"IOI_OLOGIC{i}_{p}" for p in ("D1", "T1")} |
                 {p: f"LIOI_OLOGIC{i}_{p}" for p in ("OQ", "TQ")})
            site(switch, f"TIEOFF_X0Y{y}", "TIEOFF", 0, 0, {"HARD0": "GND_WIRE"})
            selector(y, 0, "GND_WIRE", "GFAN1")
            selector(y, 0, "GFAN1", "IMUX_L15")
            selector(y, 0, "NN2END1" if y == 27 else "NR1END1", "IMUX_L34")
            for n, source, sink in ((34, "D1", "O"), (15, "T1", "T")):
                alias(switch, f"IMUX_L{n}", interface, f"INT_INTERFACE_IMUX{n}")
                alias(interface, f"INT_INTERFACE_IMUX{n}", term, f"TERM_INT_IMUX{n}")
                alias(term, f"TERM_INT_IMUX{n}", io, f"IOI_IMUX{n}_{local}")
                pip(io, f"IOI_IMUX{n}_{local}", f"IOI_OLOGIC{i}_{source}")
                pip(io, f"IOI_OLOGIC{i}_{source}", f"LIOI_OLOGIC{i}_{sink}Q", mode="pseudo")
                pip(io, f"LIOI_OLOGIC{i}_{sink}Q", f"LIOI_{sink}{i}")
                alias(io, f"LIOI_{sink}{i}", pad, f"IOB_{sink}{i}")

    logic, right = "CLBLL_L_X2Y25", "INT_L_X2Y25"
    selector(26, 2, "EE2END0", "SL1BEG0")
    alias("INT_L_X2Y26", "SL1BEG0", right, "SL1END0")
    site(logic, "SLICE_X1Y25", "SLICEL", 1, 0,
         {"A3": "CLBLL_L_A3", "A5": "CLBLL_L_A5", "A": "CLBLL_L_A"})
    for mux, pin in ((0, 3), (9, 5)):
        for source in ("EE2END0", "SL1END0"):
            selector(25, 2, source, f"IMUX_L{mux}")
        alias(right, f"IMUX_L{mux}", logic, f"CLBLL_IMUX{mux}")
        pip(logic, f"CLBLL_IMUX{mux}", f"CLBLL_L_A{pin}")
    pip(logic, "CLBLL_L_A", "CLBLL_LOGIC_OUTS8")
    alias(logic, "CLBLL_LOGIC_OUTS8", right, "LOGIC_OUTS_L8")
    selector(25, 2, "LOGIC_OUTS_L8", "WW2BEG0")
    cross(25, "WW2A0", "WW2END0", "WW2BEG0")
    selector(25, 0, "WW2END0", "NN2BEG1")
    alias("INT_L_X0Y25", "NN2BEG1", "INT_L_X0Y26", "NN2A1")
    alias("INT_L_X0Y26", "NN2A1", "INT_L_X0Y27", "NN2END1")
    selector(27, 0, "NN2END1", "NR1BEG1")
    alias("INT_L_X0Y27", "NR1BEG1", "INT_L_X0Y28", "NR1END1")
    return dict(package=balls, wire_pairs=len(aliases), directional_pips=dict(Counter(k for k, _ in pips.values())),
                missing_delays=[name for name, (_, delay) in pips.items() if delay is None],
                timing="not_verified", electrical="not_run", hardware="not_run")


def selected(values, fields):
    return all((key in values) == bool(value) for key, value in fields.items())


class Reader:
    def __init__(self, inventory, read, grid):
        self.inv = inventory
        self.grid = grid
        self.features = {}
        for kind in ("liob33", "lioi3", "int_l", "clbll_l"):
            for row in read(f"segbits_{kind}.db").splitlines():
                key, *fields = row.split()
                self.features[key] = fields
        self.sites = {}
        self.edges = {}
        self.muxes = {}
        for y, ball in ROWS.items():
            i = y % 2
            pad = f"LIOB33_X0Y{y - 1 + i}"
            io = pad.replace("LIOB33", "LIOI3")
            io_features = ("IN_TERM.NONE", IN_ONLY, "LVCMOS25_LVCMOS33_LVTTL.IN") if y < 27 else (DRIVE, SLOW)
            settings = self.fields(pad, *[f"IOB_Y{i}."+f for f in ("PULLTYPE.NONE", *io_features)])
            if y < 27:
                direct = self.fields(io, f"IDELAY_Y{i}.IDELAY_TYPE_FIXED", f"ILOGIC_Y{i}.IDELMUXE3.P1",
                                     f"ILOGIC_Y{i}.ISERDES.MODE.MASTER", f"ILOGIC_Y{i}.ISERDES.NUM_CE.N1",
                                     f"ILOGIC_Y{i}.ZINV_D")
                self.edges[f"ILOGIC_X0Y{y}.D", f"INT_L_X0Y{y}.LOGIC_OUTS_L18"] = direct
                self.edge(0, y, "LOGIC_OUTS_L18", "EE2BEG0", f"INT_L_X2Y{y}.EE2END0")
            else:
                settings.update(self.selector(0, y, "GFAN1", "GND_WIRE"))
                settings.update(self.selector(0, y, "IMUX_L15", "GFAN1"))
                settings.update(self.fields(io, f"OLOGIC_Y{i}.ZINV_T1"))
                direct = self.fields(io, f"OLOGIC_Y{i}.OMUX.D1", f"OLOGIC_Y{i}.OQUSED",
                                     f"OLOGIC_Y{i}.OSERDES.DATA_RATE_TQ.BUF")
                # Zero is an explicit polarity here, not the FASM operation of
                # assigning zero to a feature (which would make no writes).
                inverted = self.fields(io, f"OLOGIC_Y{i}.IS_D1_INVERTED")
                direct.update({key: 0 for key in inverted})
                self.edges[f"OLOGIC_X0Y{y}.D1", f"IOB_X0Y{y}.O"] = direct
                self.edge(0, y, "NN2END1" if y == 27 else "NR1END1", "IMUX_L34", f"OLOGIC_X0Y{y}.D1")
            self.sites[ball] = settings

        self.edge(2, 26, "EE2END0", "SL1BEG0", "INT_L_X2Y25.SL1END0")
        for mux, pin in ((0, 3), (9, 5)):
            for src in SOURCE_PIN:
                self.edge(2, 25, src, f"IMUX_L{mux}", f"CLBLL_L_A{pin}")
        self.edge(2, 25, "LOGIC_OUTS_L8", "WW2BEG0", "INT_L_X0Y25.WW2END0")
        self.edge(0, 25, "WW2END0", "NN2BEG1", "INT_L_X0Y27.NN2END1")
        self.edge(0, 27, "NN2END1", "NR1BEG1", "INT_L_X0Y28.NR1END1")
        self.lut = []
        for row in range(64):
            field = self.fields("CLBLL_L_X2Y25", f"SLICEL_X1.ALUT.INIT[{row:02}]")
            (pos, value), = field.items()
            check("INIT polarity", value, 1)
            self.lut.append(pos)
        check("distinct INIT", len(set(self.lut)), 64)

    def fields(self, tile, *names):
        data = self.grid[tile]
        bits = data["bits"]["CLB_IO_CLK"]
        result = {}
        for name in names:
            for token in self.features[data["type"] + "." + name]:
                far, word, bit, value = artix.address(bits, token)
                check(name+" consistency", result.setdefault((far, word, bit), value), value)
        return result

    def selector(self, x, y, dest, src):
        tile = f"INT_L_X{x}Y{y}"
        if (tile, dest) not in self.muxes:
            # All published alternatives matter, not only the two chosen
            # paths. A valid code for a driver outside this window is wrong.
            self.muxes[tile, dest] = {
                key.split(".")[-1]: self.fields(tile, key.split(".", 1)[1])
                for key in self.features if key.startswith(f"INT_L.{dest}.")
            }
        return self.muxes[tile, dest][src]

    def edge(self, x, y, src, dest, target):
        self.edges[f"INT_L_X{x}Y{y}.{src}", target] = self.selector(x, y, dest, src)

    def bit(self, loc):
        far, word, bit = loc
        check("configuration outside ECC", word == 50 and bit < 13, False)
        return self.inv.indices[far] * bank.DATA_BITS + 32 * word + bit - 13 * (word >= 50)

    def check_package(self, packed, permutation):
        device, graph = packed["device"], packed["graph"]
        self.inv.records(device)
        wires = packed["bindings"]["wires"]
        check("pools", packed["bindings"]["pools"], {"xc7a35t_lut6": 20800})
        check("counts", (len(device["sites"]), len(wires), len(self.edges)), (5, 21, 16))

        def compare(name, values, fields):
            check(name, sorted(values), sorted(2 * self.bit(loc) + v for loc, v in fields.items()))

        for site in device["sites"]:
            pins = {key: wires[value] for key, value in site["pins"].items()}
            ball = site["pad"]
            if ball is None:
                check("logic", (site["name"], site["kind"]), (LOGIC, "lut"))
                expected = {f"I{i}": f"CLBLL_L_A{p+1}" for i, p in enumerate(permutation)}
                check("LUT inputs", pins, dict(expected, O="INT_L_X2Y25.LOGIC_OUTS_L8"))
                check("table rows", len(site["params"]), 64)
                for logical, writes in enumerate(site["params"]):
                    row = sum(((logical >> i) & 1) << p for i, p in enumerate(permutation))
                    compare(f"row {logical}", writes, {self.lut[row]: 1})
            else:
                y, = [index for index, pad in ROWS.items() if ball == pad]
                check("site "+ball, site["name"], f"IOB_X0Y{y}")
                expected = {"O": f"ILOGIC_X0Y{y}.D"} if y < 27 else {"I": f"IOB_X0Y{y}.O"}
                check("pad wire "+ball, pins, expected)
                compare(ball, site["writes"], self.sites[ball])
        pending = self.edges.copy()
        for src, outgoing in zip(wires, graph["edges"], strict=True):
            for e in outgoing:
                target = src, wires[e["to"]]
                check("inverted edge", e["invert"], False)
                offset = e["start"]
                compare(str(target), graph["writes"][offset:offset+e["count"]], pending.pop(target))
        check("missing edges", list(pending), [])

    def ones(self, image):
        check("bytes", len(image), self.inv.size)
        for i, pad in enumerate(self.inv.pads):
            check(f"padding {i}", image[pad:pad+808].count(0), 808)
        values = set()
        for far, offset in self.inv.offsets.items():
            words = WORDS.unpack_from(image, offset)
            check(f"ECC {far:08x}", words[50] & 0x1fff, ecc(words))
            for word, data in enumerate(words):
                if word == 50:
                    data &= ~0x1fff
                while data:
                    values.add((far, word, (data & -data).bit_length() - 1))
                    data &= data - 1
        return values

    def decode(self, image, pins, change):
        values = self.ones(image)

        def driver(x, y, dest):
            tile = f"INT_L_X{x}Y{y}"
            return [src for src, fields in self.muxes[tile, dest].items() if selected(values, fields)]

        for y in (25, 26):
            check(f"{ROWS[y]} receive", selected(values, self.sites[ROWS[y]]), True)
            check(f"{ROWS[y]} direct", selected(values, self.edges[
                f"ILOGIC_X0Y{y}.D", f"INT_L_X0Y{y}.LOGIC_OUTS_L18"]), True)
            check(f"{ROWS[y]} source", driver(0, y, "EE2BEG0"), ["LOGIC_OUTS_L18"])
        check("vertical input", driver(2, 26, "SL1BEG0"), ["EE2END0"])
        sources = driver(2, 25, "IMUX_L0"), driver(2, 25, "IMUX_L9")
        check("two independent inputs", sorted(sources), [["EE2END0"], ["SL1END0"]])
        a3, a5 = [SOURCE_PIN[item[0]] for item in sources]

        check("O6", driver(2, 25, "WW2BEG0"), ["LOGIC_OUTS_L8"])
        check("return path", driver(0, 25, "NN2BEG1"), ["WW2END0"])
        outputs = [y for y in (27, 28) if driver(0, y, "IMUX_L34")]
        check("single output", len(outputs), 1)
        y, = outputs
        check("ball", ROWS[y], pins["q"])
        check("output leg", driver(0, 27, "NR1BEG1"), ["NN2END1"] if y == 28 else [])
        check("output source", driver(0, y, "IMUX_L34"), ["NN2END1" if y == 27 else "NR1END1"])
        check("enable source", driver(0, y, "GFAN1"), ["GND_WIRE"])
        check("enable leg", driver(0, y, "IMUX_L15"), ["GFAN1"])
        check("drive", selected(values, self.sites[ROWS[y]]), True)
        check("output buffer", selected(values, self.edges[f"OLOGIC_X0Y{y}.D1", f"IOB_X0Y{y}.O"]), True)

        active = [pair for pair, fields in self.edges.items() if selected(values, fields)]
        check("switch count", len(active), 11 + int(y == 28))
        known = set(self.lut)
        for fields in ([self.edges[p] for p in active] + [self.sites[p] for p in pins.values()]):
            known.update(loc for loc, level in fields.items() if level)
        check("unexpected ones", len(values - known), 0)
        # The logic vector comes from the physical wire order, not the
        # logical input sequence or candidate circuit.json.
        expected = 0
        for row, loc in enumerate(self.lut):
            levels = {a3: (row >> 2) & 1, a5: (row >> 4) & 1}
            a, b = levels[pins["a"]], levels[pins["b"]]
            q = (a ^ b) if change else (a & (1-b))
            check("physical row "+str(row), int(loc in values), q)
            expected |= q << row
        return dict(a3=a3, a5=a5, output=ROWS[y], init=f"{expected:016x}", rows=64,
                    enabled=sorted(active), ones=len(values))

    def faults(self, audit, image, pins):
        # Change complete, valid electrical/routing codes where possible.
        def change(field, actual, *locations):
            audit.reject(field, actual, self.decode, toggle(self.inv, image, *locations), pins, False)

        def replace(field, actual, old, new):
            changes = (key for key in old.keys() | new.keys() if old.get(key, 0) != new.get(key, 0))
            change(field, actual, *changes)

        change("K17 direct", False, *self.fields("LIOI3_X0Y25", "ILOGIC_Y1.IDELMUXE3.P0"))
        old = self.fields("LIOB33_X0Y27", "IOB_Y1."+DRIVE)
        other = self.fields("LIOB33_X0Y27", "IOB_Y1.LVCMOS33_LVTTL.DRIVE.I12_I8")
        replace("drive", False, old, other)
        change("enable leg", [], *[key for key, v in self.selector(0, 27, "IMUX_L15", "GFAN1").items() if v])
        replace("output source", ["WW2END0"], self.selector(0, 27, "IMUX_L34", "NN2END1"),
                self.selector(0, 27, "IMUX_L34", "WW2END0"))
        change("physical row 0", 1, self.lut[0])
        change("unexpected ones", 1, (0x00c0017f, 100, 31))


def reconcile(files, pins, result, permutation):
    report = json.loads(files["report.json"])
    check("synthesis", report["resources"], {"input": 2, "output": 1, "lut": 1})
    check("timing", report["timing"], "not_verified")
    check("uncharacterized switches", report["unknown_switch_delays"], len(result["enabled"]))
    layout = json.loads(files["layout.json"])
    cells = json.loads(files["circuit.json"])["cells"]
    binding = report["device_bindings"]
    wires = binding["wires"]
    switches = {(e["from"], e["index"]): (wires[e["from"]], wires[e["to"]]) for e in binding["switches"]}
    active = [switches[tuple(hop)] for route in layout["routes"].values() for hop in route]
    check("actual switches", sorted(active), result["enabled"])
    drivers = {}
    for cell, index in zip(cells, layout["sites"], strict=True):
        site = binding["sites"][index]
        if cell["kind"] == "lut":
            check("ALUT placement", site["name"], LOGIC)
            lut = cell
        else:
            check(cell["name"], site["pad"], pins[cell["name"]])
            if cell["kind"] == "input":
                drivers[cell["outputs"]["O"]] = site["pad"]
    check("seed", report["seed"], 1)
    ports = {}
    for physical, key in ((2, "a3"), (4, "a5")):
        port = f"I{permutation.index(physical)}"
        net = lut["inputs"][port]
        ports[port] = drivers[net]
        check("routed " + key, ports[port], result[key])
        # The union of used switches cannot identify swapped net ownership.
        edges = [switches[tuple(hop)] for hop in layout["routes"][str(net)]]
        y, = [y for y, ball in ROWS.items() if ball == drivers[net]]
        path = [f"ILOGIC_X0Y{y}.D", f"INT_L_X0Y{y}.LOGIC_OUTS_L18", f"INT_L_X2Y{y}.EE2END0"]
        if y == 26:
            path.append("INT_L_X2Y25.SL1END0")
        path.append(f"CLBLL_L_A{physical+1}")
        check("net " + key, sorted(edges), sorted(zip(path, path[1:])))
    check("table connections", sorted(lut["inputs"]), sorted(ports))
    check("parameter count", len(lut["params"]), 64)
    for row, bit in enumerate(lut["params"]):
        address = sum(((row >> i) & 1) << j for i, j in enumerate(permutation))
        check("reordered input", bit, int(result["init"], 16) >> address & 1)
    return ports


def exercise(kit, audit, report):
    @cache
    def read(path):
        return audit.read("xray", "artix7/"+path)

    artix.part_id(artix.part_record(read))
    grid = json.loads(read("xc7a50t/tilegrid.json"))
    report["topology"] = topology(audit, read, grid)
    reader = Reader(bank.Inventory(bank.addresses(audit)), read, grid)
    base = json.loads((HERE/"pins.json").read_bytes())
    check("initial pins", base["pins"], dict(a="K17", b="L17", q="M19"))
    design = (HERE/TOP).read_bytes()
    report["simulation"] = []
    for value in ("false", "true"):
        vectors = [json.dumps(dict(inputs=dict(a=a, b=b), expect=dict(
            q=int(a != b if value == "true" else a > b)))) for a, b in product((0, 1), repeat=2)]
        trace = kit.invoke(kit.out/("sim-"+value), {TOP: design, "vectors.jsonl": "\n".join(vectors)+"\n"},
                           [TOP, "-P", "CHANGE="+value, "--sim", "vectors.jsonl"])
        summary = json.loads(trace.splitlines()[-1])
        check("logic rows", summary["checked"], 4)
        report["simulation"].append(summary)

    prior = report["prior"] = dict(device_source=BASELINE)
    old = read_bytes(BASELINE, (HERE/"device.toml").relative_to(ROOT))
    replay(kit, audit, prior, reader, design, base, old, PRIOR, "prior-")
    replay(kit, audit, report, reader, design, base, (HERE/"device.toml").read_bytes(), NATURAL, "")
    check("ten paired transfers", len(report["deliveries"]), 10)
    for old, new in zip(prior["deliveries"], report["deliveries"], strict=True):
        label = old["label"]
        check(label+" decoded", {k: v for k, v in new.items() if k != "ports"},
              {k: v for k, v in old.items() if k != "ports"})
        before = kit.out / ("prior-"+label) / "work/out"
        after = kit.out / label / "work/out"
        check(label+" complete payload", (before/"image.bit").read_bytes() == (after/"image.bit").read_bytes(), True)
        identities = [json.loads((folder/"report.json").read_bytes()) for folder in (before, after)]
        for field in ("sources", "pins", "part", "package", "seed", "resources"):
            check(label+" "+field, identities[0][field], identities[1][field])
    report.update(status="pass", full_bitstream="not_run", timing="not_verified", board="not_run")


def without(text, switch):
    first = text.index(f'[[switches]]\nname = "{switch}"'.encode())
    last = text.index(b'[[switches]]', first+1)
    return text[:first] + text[last:]


def replay(kit, audit, report, reader, design, base, device, permutation, prefix):
    source = {SOURCE: device}
    compiled = kit.out / (prefix+"compile")
    receipt = report["compile"] = kit.command(compiled, source, "device", "compile", "data",
                                              "--out", "out")
    check("device", (receipt["part"], receipt["package"]), ("xc7a35t-1-io-observation", "cpg236"))
    packed = {PACK: (compiled/"work/out/device.pir.json").read_bytes()}
    reader.check_package(json.loads(packed[PACK]), permutation)
    results = report["deliveries"] = []

    def deliver(label, data, binding, change=False, reject=(), records=results):
        dest = kit.out / (prefix+label)
        pins = json.dumps(binding)
        reply = kit.command(dest, {**data, TOP: design, "pins.json": pins}, "implement", TOP,
                            "-P", "CHANGE="+str(change).lower(), "--device-data", "data",
                            "--pins", "pins.json", "--seed", "1", "--out", "out", reject=reject)
        if reject:
            return reply
        files = {p.name: p.read_bytes() for p in (dest/"work/out").iterdir()}
        check_bundle(reply, files, pins)
        decoded = reader.decode(files["image.bit"], binding["pins"], change)
        ports = reconcile(files, binding["pins"], decoded, permutation)
        records.append(dict(label=label, bytes=len(files["image.bit"]), ports=ports, **decoded))
        return files

    original = deliver("direct", source, base)
    reader.faults(audit, original["image.bit"], base["pins"])
    for a, b in (("K17", "L17"), ("L17", "K17")):
        for q in ("M19", "M18"):
            binding = dict(base, pins=dict(a=a, b=b, q=q))
            label = a+"-"+q
            ordinary = deliver(label, packed, binding)
            changed = deliver(label+"-changed", packed, binding, True)
            diff = reader.ones(ordinary["image.bit"]) ^ reader.ones(changed["image.bit"])
            check("functional edit only", (len(diff), diff <= set(reader.lut)), (16, True))
            if a == "K17":
                bank.inspect(kit, prefix+label+"-inspect", packed, ordinary["image.bit"],
                             {9278972: q == "M18", 9282184: q == "M19"})
    report["wrong_package"] = deliver("bad-package", packed, dict(base, package="csg324"),
                                      reject=["part/package mismatch"])
    cut = {SOURCE: without(device, "INT_L_X2Y25.WW2BEG0.LOGIC_OUTS_L8")}
    report["cut"] = deliver("broken-return", cut, base, reject=["E_IMPLEMENT"])
    if permutation == NATURAL:
        options = report["limited"] = []
        limited = without(device, "INT_L_X2Y25.IMUX_L0.EE2END0")
        swapped = deliver("force-swap", {SOURCE: limited}, base, records=options)
        check("forced ports", options[0]["ports"], {"I2": "L17", "I4": "K17"})
        check("forced INIT", options[0]["init"], "0f0f00000f0f0000")
        check("original INIT", results[0]["init"], "0000f0f00000f0f0")
        changes = reader.ones(swapped["image.bit"]) ^ reader.ones(original["image.bit"])
        rows = changes.intersection(reader.lut)
        permitted = set()
        for mux in ("IMUX_L0", "IMUX_L9"):
            for src in SOURCE_PIN:
                permitted.update(reader.selector(2, 25, mux, src))
        check("swap-only writes", (len(rows), bool(changes - rows), changes <= permitted | rows),
              (32, True, True))
        stale = toggle(reader.inv, swapped["image.bit"], *rows)
        audit.reject("physical row 4", 1, reader.decode, stale, base["pins"], False)
        broken = without(limited, "INT_L_X2Y25.IMUX_L9.EE2END0")
        report["cut_input"] = deliver("broken-input", {SOURCE: broken}, base, reject=["E_IMPLEMENT"])

        # Preserve both original ordinals. Change only board constraints.
        blocked = ["INT_L_X2Y25.IMUX_L0.EE2END0"]
        rerouted = report["rerouted"] = []
        same = deliver("same-package", packed, dict(base, disabled_switches=blocked), records=rerouted)
        check("same physical image", same["image.bit"] == swapped["image.bit"], True)
        check("same physical pins", rerouted[0]["ports"], options[0]["ports"])
        receipt = json.loads(same["report.json"])
        check("original graph", receipt["data_sha256"], json.loads(ordinary["report.json"])["data_sha256"])
        check("disabled switch", receipt["disabled_switches"], blocked)
        both = dict(base, disabled_switches=blocked + ["INT_L_X2Y25.IMUX_L9.EE2END0"])
        report["sealed_input"] = deliver("sealed-input", packed, both, reject=["E_IMPLEMENT"])
    restored = deliver("restore", packed, base)
    for key in ("image.bit", "circuit.json", "layout.json"):
        check("recovered "+key, restored[key] == original[key], True)
    report["restored"] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xumi", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.out.mkdir()
    audit = Audit()
    report = dict(revision=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                  inputs=audit.inputs, rejections=audit.rejections, status="failed")
    try:
        exercise(Kit(args.xumi, args.out, "interpreter"), audit, report)
    except Exception as exc:
        report["failure"] = str(exc)
        raise
    finally:
        emit(args.out / "report.json", report)


if __name__ == "__main__":
    main()
