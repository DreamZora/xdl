"""Reconstruct ALM rows, clock selectors and H3 paths from full physical data columns."""

import argparse
import json
from pathlib import Path
import re
import subprocess

from experiments.stage196.harness import Kit, PACK, SOURCE, emit
from experiments.through197.kits.models import check_bundle
from . import cv_logic as logic, cv_logic_link as link, cv_select, cv_window, cyclone
from .common import Audit, check

HERE = Path(__file__).with_name("cv-bank")
PART = "5CSEBA6U23I7-observation"
PAIR = dict(cv_select.PAIR, a="GCLK.000.036.0004", b="GCLK.000.036.0012")
SOURCES = {"pair": cv_select.HERE, "split_match": logic.HERE, "crossing": link.HERE}
PINS = {"pair": PAIR, "split_match": logic.pins(0, 0, 0), "crossing": link.PINS}


def bit(x, y):
    check("CRAM coordinate", 0 <= x < 7605 and 32 <= y < 7024, True)
    lane, word = divmod(y + 16, 220)
    return 32 * (220 * x + word) + 31 - lane


def field_bits(positions, value):
    return {p for i, p in enumerate(positions) if value >> i & 1}


def extract(image, mapping, size):
    result = bytearray(size)
    for physical, offset in mapping.items():
        if image[physical // 8] >> (physical % 8) & 1:
            result[offset // 8] |= 1 << (offset % 8)
    return bytes(result)


def changed(before, after, positions):
    expected = bytearray(before)
    for p in positions:
        expected[p // 8] ^= 1 << (p % 8)
    check("exact change including untouched columns", expected == after, True)
    return [divmod(p, 8) for p in sorted(positions)]


class Columns:
    def __init__(self, audit, report):
        report["part"] = cyclone.package(audit)
        die = audit.read("mistral", "libmistral/cvd-sx120f.cc")
        shape = re.search(r"(\d+),\s+(\d+),\s+// cram size", die)
        width, height = map(int, shape.groups())
        words = int(die.split("// frame size")[1].split(",")[0]) - 7
        check("physical data geometry", (width, height, words), (7605, 7024, 220))
        self.size = width * words * 4
        check("sector 0", divmod(bit(1473, 1156), 8), (1296531, 2))
        check("sector 1", divmod(bit(1474, 1070), 8), (1297947, 3))
        check("first data row", bit(0, 32), 48 * 32 + 31)
        check("last data row", bit(7604, 7023), self.size * 8 - 32)

        self.groups, _, self.inv = cv_window.oracle(audit)
        self.reader = link.reference(audit, self.groups, {})
        alm = {}
        self.local = logic.reference(audit, alm)
        self.physical = {
            slot: {field: [bit(*pos) for pos in values] for field, values in fields.items()}
            for slot, fields in alm["coordinates"].items()
        }
        self.table = {bit(*p): logic.offset(p) for fields in alm["coordinates"].values()
                      for row in fields.values() for p in row}
        self.selectors = {dst: [bit(*p) for p in group["positions"]]
                          for dst, group in self.reader.selectors.items()}
        self.routes = {p: self.reader.selectors[dst]["offset"] + i
                       for dst, positions in self.selectors.items() for i, p in enumerate(positions)}
        self.addresses = self.table.keys() | self.routes.keys()
        check("distinct fields", (len(self.table), len(self.routes), len(self.addresses)), (150, 138, 288))
        self.idle = set()
        for dst, positions in self.selectors.items():
            self.idle.update(field_bits(positions, self.reader.selectors[dst]["default"]))
        report["columns"] = dict(count=width, words=words, bytes=self.size, known=len(self.addresses),
                                 defaults=sorted(self.idle), selectors=self.selectors, tables=self.physical)

    def check_fields(self, graph, wires):
        # Check by destination first. Translating an unknown address into
        # a compact index would lose the failing node and code position.
        for src, row in zip(wires, graph["edges"], strict=True):
            for edge in row:
                dst = wires[edge["to"]]
                first = edge["start"]
                writes = graph["writes"][first:first + edge["count"]]
                expected = sorted(self.selectors.get(dst, ()))
                actual = sorted(w >> 1 for w in writes)
                check(f"{src} -> {dst} physical addresses", actual, expected)

    def verify(self, package, audit):
        device = package["device"]
        check("defaults", sorted(device["ones"]), sorted(self.idle))
        frames = device["recipe"]["frames"]
        check("data columns", len(frames), 7605)
        for x, frame in enumerate(frames):
            check(f"column {x}", frame["source"], [x * 7040, 880])
        logic.verify_pack(package, self.physical)

        wires = package["bindings"]["wires"]
        fixed = set()
        for site in device["sites"]:
            if site["kind"] != "truth:10":
                continue
            src, dst = (wires[site["pins"][p]] for p in ("I0", "O"))
            group = self.groups[dst]
            expected = [2 * p + ((group["sources"][src] >> i) & 1)
                        for i, p in enumerate(self.selectors[dst])]
            check(site["name"] + " physical selection", sorted(site["writes"]), sorted(expected))
            fixed.add((src, dst))
        check("fixed inputs", fixed, {(src, dst) for dst in cv_window.SCLK
                                      for src in self.groups[dst]["sources"] if src not in link.REFS})
        # Convert each absolute physical bit back into the observation bit
        # expected by the original independent reader. Preserve source order,
        # write polarity and duplicate edges, so its checks still apply.
        graph = package["graph"]
        self.check_fields(graph, wires)
        # Corrupt just one programmed zero per destination, as in the first
        # failed projection. A blank output column cannot detect this fault.
        for dst, y in zip(link.RECV[1], (1632, 1628), strict=True):
            correct = bit(1053, y)
            wrong = bit(1051, y)
            writes = graph["writes"].copy()
            writes[writes.index(2 * correct)] = 2 * wrong
            expected = sorted((set(self.selectors[dst]) - {correct}) | {wrong})
            audit.reject(f"{link.TD[1]} -> {dst} physical addresses", expected, self.check_fields,
                         dict(graph, writes=writes), wires)
        relative = [2 * self.routes[w >> 1] + (w & 1) for w in graph["writes"]]
        self.reader.verify_pack(dict(package, graph=dict(graph, writes=relative)))

    def decode(self, image, design, pins, key=9):
        check("payload length", len(image), self.size)
        active = {p for p in self.addresses if image[p // 8] >> (p % 8) & 1}
        observed = bytearray(self.size)
        for p in active:
            observed[p // 8] |= 1 << (p % 8)
        check("unmapped write", observed == image, True)
        if design == "split_match":
            check("idle routing", active.intersection(self.routes), self.idle)
            slot = int(pins["hit"].split(".")[0])
            return logic.decode(extract(image, self.table, 60), slot, pins, key, self.local)
        check("idle logic", len(active.intersection(self.table)), 0)
        routes = extract(image, self.routes, 19)
        if design == "pair":
            check("unused H3 and local clocks", any(routes[4:]), False)
            wanted = {pins["x"]: pins["a"], pins["y"]: pins["b"]}
            paths = cv_select.replay(routes[:4], self.groups, self.inv, wanted)
            return dict(paths=paths, samples=64, selectors=routes[:4].hex())
        return dict(paths=self.reader.decode(routes, pins), samples=16, selectors=routes.hex())


def inspect(kit, data, label, image, points):
    args = [arg for p in points for arg in ("--bit", str(p))]
    received = kit.command(kit.out / ("inspect-" + label), {**data, "raw.bit": image},
                           "device", "inspect", "data", "--image", "raw.bit", *args)
    check("physical transfer", received["image"],
          dict(packets=7605, bytes=len(image), trimmed_bytes=0, skipped=0))
    for (p, level), item in zip(points.items(), received["matches"], strict=True):
        check("native bit", (item["bit"], item["value"], item["sent"]), (p, bool(level), True))
    return points


def controls(audit, reader, images):
    pair = images["pair"]["image.bit"]
    logic_image = images["split_match"]["image.bit"]
    crossing = images["crossing"]["image.bit"]

    def flip(image, *positions):
        result = bytearray(image)
        for p in positions:
            result[p // 8] ^= 1 << (p % 8)
        return result

    audit.reject("payload length", reader.size - 880, reader.decode, crossing[:-880], "crossing", link.PINS)
    audit.reject("unmapped write", False, reader.decode, flip(pair, bit(7604, 7023)), "pair", PAIR)
    audit.reject("unmapped write", False, reader.decode, flip(pair, 31), "pair", PAIR)
    audit.reject("outputs row 9", dict(hit=0, reject=1), reader.decode, flip(logic_image, bit(1509, 1631)),
                 "split_match", PINS["split_match"])
    group = reader.selectors[cv_window.SCLK[1]]
    audit.reject(cv_window.SCLK[1]+" code", 2, reader.decode, flip(pair, group[0], group[1]), "pair", PAIR)
    # At x17 a valid TD selector can bypass H3 and take a local GIN.
    group = reader.selectors[link.TD[0]]
    bypass = flip(crossing, group[1], group[3], group[7])
    audit.reject(link.TD[0]+" outside", link.SEND[1][1], reader.decode, bypass, "crossing", link.PINS)


def column_tags(kit, audit, reader, text, reference):
    # Every column has a distinct value even when no active feature uses it.
    markers = [7040 * x + 219 * 32 + i for x in range(7605)
               for i in range(13) if (x + 1) & (1 << i)]
    check("tag overlap", reader.addresses.isdisjoint(markers), True)
    initial = sorted(reader.idle) + markers
    tagged = re.sub(rb"^ones = .*?$", b"ones = " + json.dumps(initial).encode(), text, flags=re.M)
    dest = kit.out / "tagged"
    inputs = {SOURCE: tagged, "pair.xum": (cv_select.HERE / "pair.xum").read_bytes(),
              "pins.json": (HERE / "pair.json").read_bytes()}
    response = kit.command(dest, inputs, "implement", "pair.xum", "--device-data", "data",
                           "--pins", "pins.json", "--seed", "1", "--out", "out")
    files = {p.name: p.read_bytes() for p in (dest / "work/out").iterdir()}
    check_bundle(response, files, inputs["pins.json"])

    def read(image):
        check("tagged bytes", len(image), reader.size)
        observed = bytearray(image)
        for x in range(7605):
            start = 880 * x + 876
            check(f"column tag {x}", int.from_bytes(observed[start:start+2], "little") & 8191, x + 1)
            observed[start] = 0
            observed[start+1] &= 0xe0
        check("untagged transfer", observed == reference, True)

    raw = files["image.bit"]
    read(raw)
    audit.reject("column tag 0", 7605, read, raw[-880:] + raw[880:-880] + raw[:880])
    return dict(distinct_columns=7605, tagged_bits=len(markers), bytes=len(raw))


def exercise(kit, audit, report):
    reader = Columns(audit, report)
    text = (HERE / "device.toml").read_bytes()
    receipt = report["compile"] = kit.command(kit.out / "pack", {SOURCE: text},
                                              "device", "compile", "data", "--out", "out")
    check("shared package", [receipt[k] for k in ("part", "package", "wires", "sites", "switches", "bits")],
          [PART, "internal-no-pads", 57, 47, 31, 53539200])
    packed = (kit.out / "pack/work/out/device.pir.json").read_bytes()
    data = {PACK: packed}
    reader.verify(json.loads(packed), audit)
    runs = report["deliveries"] = []
    original = {}

    def submit(phase, design, pins=None, key=9):
        label = phase + "-" + design
        directory = kit.out / label
        binding = json.loads((HERE / (design + ".json")).read_bytes())
        check("base taps", binding, dict(part=PART, package="internal-no-pads", pins=PINS[design]))
        if pins is not None:
            binding["pins"] = pins
        pins = binding["pins"]
        name = design + ".xum"
        request = {**data, name: (SOURCES[design] / name).read_bytes(), "pins.json": json.dumps(binding)}
        options = ("-P", f"KEY={key}") if design == "split_match" else ()
        response = kit.command(directory, request, "implement", name, "--device-data", "data",
                               "--pins", "pins.json", "--seed", "1", "--out", "out", *options)
        files = {p.name: p.read_bytes() for p in (directory / "work/out").iterdir()}
        image = files["image.bit"]
        decoded = reader.decode(image, design, pins, key)
        check_bundle(response, files, request["pins.json"])
        check("package identity", response["data_sha256"], receipt["data_sha256"])
        check("unverified timing", response["timing"], "not_verified")
        if design == "split_match":
            logic.reconcile(files, decoded, 1)
            if phase in ("base", "edit"):
                points = {0: 0, reader.size * 8 - 1: 0,
                          bit(1509, 1631): int(key == 9), bit(1519, 1631): int(key == 25)}
                decoded["inspected"] = inspect(kit, data, label, image, points)
        elif design == "pair":
            check("sector inverters", response["resources"], {"input": 2, "output": 2, "truth:10": 2})
            check("clock paths", response["switches"], 6)
        else:
            link.reconcile(files, decoded["paths"])
            check("H3 routes", (response["switches"], response["unknown_switch_delays"]), (25, 25))
        if phase == "base":
            original[design] = files
        if phase == "restore":
            for product in ("layout.json", "circuit.json", "image.bit"):
                check(label+" "+product, files[product] == original[design][product], True)
        runs.append(dict(label=label, bytes=len(image), pins=pins, **decoded))
        return image

    clocks = submit("base", "pair")
    table = submit("base", "split_match")
    paths = submit("base", "crossing")
    swaps = {**PAIR, "x": PAIR["y"], "y": PAIR["x"]}
    hclk = {reader.selectors[dst][i] for dst in cv_window.HCLK for i in (2, 7)}
    changes = report["changes"] = {}
    changes["clock"] = changed(clocks, submit("swap", "pair", swaps), hclk)
    changes["logic"] = changed(table, submit("edit", "split_match", key=25), {bit(1509, 1631), bit(1519, 1631)})
    clock_swap = dict(link.PINS, left_ref=link.REFS[1], right_ref=link.REFS[0])
    changes["branch"] = changed(paths, submit("swap", "crossing", clock_swap), hclk)
    alternate = dict(PAIR, a="GCLKFB.022.018.0000", b="RCLK.000.018.0016")
    sector = {reader.selectors[dst][n] for dst, positions in zip(cv_window.SCLK, ((0, 2), (0, 3)))
              for n in positions}
    changes["source"] = changed(clocks, submit("alt", "pair", alternate), sector)
    submit("move", "split_match", logic.pins(5, 0, 0))
    gin = dict(link.PINS, west=link.SEND[0][1])
    changes["west"] = changed(paths, submit("source", "crossing", gin),
                              {reader.selectors[link.H3[0]][i] for i in (2, 4, 7)})
    controls(audit, reader, original)
    report["tags"] = column_tags(kit, audit, reader, text, clocks)
    args = ("implement", link.TOP, "--device-data", "data", "--pins", "pins.json", "--seed", "1", "--out", "out")
    source = {link.TOP: (link.HERE / link.TOP).read_bytes()}
    report["wrong_part"] = kit.command(kit.out / "wrong", {**data, **source, "pins.json": json.dumps(link.BINDING)},
                                       *args, reject=["part/package mismatch"])
    start = text.index(b'[[switches]]\nname = "H3.014.018.0000->TD.017.018.0033"')
    broken = text[:start] + text[text.index(b"[[switches]]", start+1):]
    report["open"] = kit.command(kit.out / "open", {**source, SOURCE: broken,
                                                    "pins.json": (HERE / "crossing.json").read_bytes()},
                                 *args, reject=["E_IMPLEMENT", "joint search budget exhausted"])
    for design in SOURCES:
        submit("restore", design)
    report.update(status="pass", rbf="not_run", board="not_run", timing="not_verified")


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
