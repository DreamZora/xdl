"""Exercise complete XC7 frame payloads on an internal two-tile projection."""

from itertools import product
import json
from pathlib import Path
import struct

from experiments.stage196.harness import Kit, PACK, SOURCE
from experiments.through197.kits.models import check_bundle
from .common import Difference, check


HERE = Path(__file__).with_name("xc7-transfer")
TOP = "key_filter.xum"
PINS = json.loads((HERE / "pins.json").read_text())
WORDS = struct.Struct(">101I")
MINORS = range(16, 36)
MASK = (1 << 64) - 1


def ecc(words):
    # Work on physical word positions, including the masked check field.
    columns = 0
    for index, data in enumerate(words):
        if index == 50:
            data &= ~0x1fff
        start = 32 * index + (0x1320 if index < 7 else 0x1340 if index < 38 else 0x1360)
        while data:
            columns ^= start + (data & -data).bit_length() - 1
            data &= data - 1
    return columns ^ (((columns & 0xfff).bit_count() & 1) << 12)


def extract(image):
    check("length", len(image), 8888)
    check("padding", image[-808:].count(0), 808)
    fields = {}
    for minor, words in zip(MINORS, WORDS.iter_unpack(image[:-808]), strict=True):
        check(f"ECC {minor}", words[50] & 0x1fff, ecc(words))
        check(f"outside window {minor}", (sum(words[:50]) + (words[50] >> 13)
                                         + sum(words[53:])), 0)
        fields[minor] = words[51] | (words[52] << 32)
    return fields


def toggle(image, minor, bit, *, repair=True):
    offset = (minor - MINORS.start) * WORDS.size
    words = list(WORDS.unpack_from(image, offset))
    words[51 + bit // 32] ^= 1 << (bit % 32)
    if repair:
        words[50] = ecc(words)
    result = bytearray(image)
    WORDS.pack_into(result, offset, *words)
    return result


def cases(inlets, outlets):
    for x, (a, b) in product((0, 1), ("AA", "AB", "DC", "DD")):
        first = f"SLICE_X{x}Y25.{a}6LUT"
        second = f"SLICE_X{1-x}Y25.{b}6LUT"
        pins = {f"key[{i}]": tap for i, tap in enumerate(inlets[first])}
        pins.update(x=inlets[second][0], y=inlets[second][1], valid=outlets[second])
        yield first, second, pins


class Oracle:
    def __init__(self, ports, tables, paths, selectors):
        # The programmable input table includes *all* documented choices, not
        # just the O6 sources supported by this local projection.
        self.selectors = selectors
        self.tables = tables
        forward = {a: b for (a, b), writes in paths.items() if not writes}
        reverse = {b: a for a, b in forward.items()}
        self.inlets = {site: [reverse[pins[f"I{i}"]] for i in range(6)]
                       for site, pins in ports.items()}
        self.outlets = {site: forward[pins["O"]] for site, pins in ports.items()}
        self.origins = {wire: site for site, wire in self.outlets.items()}

    def replay(self, image, pins, code):
        fields = extract(image)
        selected = []
        for src, dst, conditions in self.selectors:
            if all((fields[minor] >> bit) & 1 == value for minor, bit, value in conditions):
                selected.append((src, dst))
        check("active PIPs", len(selected), 1)
        wire, target = selected[0]
        check("outside source", wire if wire not in self.origins else None, None)
        first = self.origins[wire]
        second = self.origins[pins["valid"]]
        check("target", target, self.inlets[second][2])
        check("key inputs", self.inlets[first], [pins[f"key[{i}]"] for i in range(6)])
        check("select inputs", self.inlets[second][:2], [pins["x"], pins["y"]])

        # Each LUT position was independently matched to an upstream INIT row.
        def lut(site):
            word = 0
            for row, pos in enumerate(self.tables[site]):
                column, bit = divmod(pos, 64)
                word |= ((fields[20 + column] >> bit) & 1) << row
            return word

        source, sink = lut(first), lut(second)
        hits = 0
        for row in range(256):
            key = row >> 2
            xy = row & 3
            expected = int(xy in (1, 2) and key != code)
            address = xy | (((source >> key) & 1) << 2)
            for high in range(8):
                result = (sink >> (address | (high << 3))) & 1
                check(f"output row {row} spare {high}", result, expected)
            hits += expected
        check("hits", hits, 126)
        check(first, source, MASK ^ (1 << code))
        check(second, sink, 0x6060606060606060)
        # 63 key rows, 16 output rows, four set routing bits. No other
        # programmed bit in either observed word may be ignored.
        check("population", sum(x.bit_count() for x in fields.values()), 83)
        return dict(first=first, second=second, source=f"{source:016x}", sink=f"{sink:016x}",
                    pip=[wire, target], checks=256 * 8)


def faults(audit, reader, record, image):
    args = (PINS["pins"], 8)
    audit.reject("length", 8484, reader.replay, image[:-404], *args)
    audit.reject("padding", 807, reader.replay, image[:-1] + b"\1", *args)
    audit.reject("ECC 20", 0x9c1, reader.replay, toggle(image, 20, 1, repair=False), *args)
    broken = toggle(image, 23, 1)
    audit.reject("active PIPs", 0, reader.replay, broken, *args)
    audit.reject("outside source", "LOGIC_OUTS_L0", reader.replay, toggle(broken, 22, 1), *args)
    audit.reject("output row 33 spare 0", 0, reader.replay, image, PINS["pins"], 9)
    errors = record["corrected_ecc_faults"] = []
    for site in ("SLICE_X0Y25.A6LUT", "SLICE_X1Y25.A6LUT"):
        for pos in reader.tables[site]:
            frame, bit = divmod(pos, 64)
            try:
                reader.replay(toggle(image, frame + 20, bit), *args)
            except Difference as err:
                check("behavioral difference", err.detail["field"].startswith("output row "), True)
                errors.append(dict(minor=frame + 20, bit=bit, **err.detail))
            else:
                raise ValueError(f"undetected {site} bit {pos}")
    for minor in (20, 22, 23, 24, 25):
        try:
            reader.replay(toggle(image, minor, 1), *args)
        except Difference as err:
            check("selector difference", err.detail["field"] in ("active PIPs", "outside source"), True)
            errors.append(dict(minor=minor, bit=1, **err.detail))
        else:
            raise ValueError(f"undetected IMUX_L0 bit at {minor}")


def simulate(kit, design, code):
    rows = []
    for key, y, x in product(range(64), range(2), range(2)):
        expected = int((x + y) == 1 and key != code)
        rows.append(json.dumps(dict(inputs=dict(x=x, y=y, key=key), expect=dict(valid=expected))))
    trace = kit.invoke(kit.out / f"sim-{code}", {TOP: design, "vectors.jsonl": "\n".join(rows)+"\n"},
                       [TOP, "-P", f"CODE={code}", "--sim", "vectors.jsonl"])
    result = list(map(json.loads, trace.splitlines()))
    check("source vectors", len(result), 257)
    summary = result.pop()
    check("source checked", summary["checked"], 256)
    return summary


def deliver(kit, folder, data, pins, code, seed, *opts, error=None, package=PINS["package"]):
    binding = json.dumps(dict(PINS, pins=pins, package=package)).encode()
    output = kit.invoke(folder, {**data, "pins.json": binding, TOP: (HERE / TOP).read_bytes()},
                        ["implement", TOP, "-P", f"CODE={code}", "--pins", "pins.json",
                         "--device-data", "data", "--seed", str(seed), "--out", "out", *opts],
                        reject=[error] if error else [])
    if error:
        return output
    bundle = {f.name: f.read_bytes() for f in (folder / "work/out").iterdir()}
    check_bundle(json.loads(output), bundle, binding)
    return bundle


def reconcile(files, decoded, seed):
    report = json.loads(files["report.json"])
    check("resources", report["resources"], {"lut": 2, "input": 8, "output": 1})
    check("timing", (report["timing"], report["switches"], report["unknown_switch_delays"]),
          ("not_verified", 12, 12))
    check("seed", report["seed"], seed)
    layout = json.loads(files["layout.json"])
    cells = json.loads(files["circuit.json"])["cells"]
    bindings = report["device_bindings"]
    sites = [bindings["sites"][i]["name"] for i in layout["sites"]]
    placed = {name: cell for cell, name in zip(cells, sites, strict=True) if cell["kind"] == "lut"}
    for side, field in (("first", "source"), ("second", "sink")):
        table = placed[decoded[side]]["params"]
        check("decoded INIT", sum(v << i for i, v in enumerate(table)), int(decoded[field], 16))
    switches = {(item["from"], item["index"]): item for item in bindings["switches"]}
    wires = bindings["wires"]
    active = [switches[tuple(hop)] for route in layout["routes"].values() for hop in route]
    check("decoded PIP", [[wires[e["from"]], wires[e["to"]]] for e in active if e["writes"]],
          [decoded["pip"]])


def exercise(exe, audit, out, ports, tables, paths, selectors, record):
    out.mkdir()
    kit = Kit(exe, out, "interpreter")
    design = (HERE / TOP).read_bytes()
    record["simulation"] = {code: simulate(kit, design, code) for code in (8, 9)}
    direct = {SOURCE: (HERE / "device.toml").read_bytes()}
    receipt = json.loads(kit.invoke(out / "pack", direct, ["device", "compile", "data", "--out", "out"]))
    check("pack", [receipt[k] for k in ("wires", "sites", "switches", "bits")],
          [112, 48, 64, 64380])
    packed = {PACK: (out / "pack/work/out/device.pir.json").read_bytes()}
    reader = Oracle(ports, tables, paths, selectors)
    record["compile"] = receipt
    record["selector_alternatives"] = len(selectors)
    attempts = record["deliveries"] = []
    images = {}

    def produce(label, pins, code, seed):
        for mode, data in (("direct", direct), ("packed", packed)):
            name = f"{label}-{code}-{seed}-{mode}"
            files = deliver(kit, out / name, data, pins, code, seed)
            image = files["image.bit"]
            decoded = reader.replay(image, pins, code)
            reconcile(files, decoded, seed)
            if mode == "direct":
                before = files
            else:
                for key in ("layout.json", "circuit.json", "image.bit"):
                    check(name + " " + key, before[key] == files[key], True)
        attempts.append(dict(label=label, seed=seed, code=code, pins=pins, **decoded))
        return image

    for index, (_, _, pins) in enumerate(cases(reader.inlets, reader.outlets)):
        if index == 0:
            check("example pins", pins, PINS["pins"])
        for seed in (1, 7, 41):
            for code in (8, 9):
                image = produce(index, pins, code, seed)
                check("seed identity", image == images.setdefault((index, code), image), True)
            before, after = [extract(images[index, code]) for code in (8, 9)]
            changed = {m: before[m] ^ after[m] for m in MINORS if before[m] != after[m]}
            check("changed bits", changed, {20 + pos // 64: 1 << (pos % 64)
                                            for pos in tables[attempts[-1]["first"]][8:10]})
    check("unique images", len(set(images.values())), 16)

    original = images[0, 8]
    check("selector witness", [extract(original)[i] for i in (20, 22, 23, 24, 25)], [2, 2, 0, 2, 2])
    faults(audit, reader, record, original)
    rejected = record["producer_errors"] = {}
    bad = dict(PINS["pins"], x="IMUX_L33", y="IMUX_L20", valid="LOGIC_OUTS_L10")
    rejected["unreachable"] = deliver(kit, out / "missing", packed, bad, 8, 1,
                                      error="no feasible placement and routing")
    rejected["package"] = deliver(kit, out / "package", direct, PINS["pins"], 8, 1,
                                 package="CPG236", error="part/package mismatch")
    rejected["timing"] = deliver(kit, out / "timing", packed, PINS["pins"], 8, 1,
                                "--opt", "timing-3", error="no early/late timing scenarios")
    check("rollback", produce("restored", PINS["pins"], 8, 1) == original, True)
    record.update(status="pass", full_bitstream="not_run", board="not_run")
