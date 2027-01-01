"""Recover two five-input ALM functions from SX120F CRAM observation windows."""

from itertools import product
import json
from pathlib import Path
import re

from experiments.stage196.harness import Kit, PACK, SOURCE
from experiments.through197.kits.models import check_bundle
from .common import Audit, Difference, check

HERE = Path(__file__).with_name("cv-logic")
TOP = "split_match.xum"
BINDING = json.loads((HERE / "pins.json").read_text())
HALVES = (("top", "T", ("C", "E0", "F0")), ("bottom", "BT", ("D", "E1", "F1")))
KEYS = (9, 25)


def field(table, name, count):
    row, = [line for line in table.splitlines() if line.split()[:2] == ["i", name]]
    coords = [tuple(map(int, token.split("."))) for token in row.split()[3:]]
    check(name + " locations", (len(coords), len(set(coords))), (count, count))
    return coords


def reference(audit, record):
    # Cross-check the die using the pinned sources, never device.toml or its pack.
    die = audit.read("mistral", "libmistral/cvd-sx120f.cc")
    columns = re.findall(r"T_([A-Z0-9]+)", die.split("// column types")[1].split("}")[0])
    check("grid", len(columns), 90)
    check("LAB column", columns[16], "LAB")
    audit.reject("LAB column", "MLAB", check, "LAB column", columns[15], "LAB")
    x = list(map(int, re.findall(r"\d+", die.split("// x to bit x")[1].split("}")[0])))[16]
    check("CRAM column", x, 1499)
    check("populated rows", bool(re.search(r"10,\s+19,\s+1,\s+1,\s+80,", die)), True)
    origin = x, 2 + 86 * 18
    source = audit.read("mistral", "data/lab-mux.txt")
    table = field(source, "lut_mask", 64)
    modes = {name: field(source, name, n) for name, n in
             (("tmode", 4), ("bmode", 4), ("arith_sel", 3))}
    for name, value, mode in (("tmode", 0, "e_0"), ("bmode", 0, "e_1"), ("arith_sel", 6, "lut")):
        row = source.split("i " + name)[1].split("\ni ")[0]
        check(name + " encoding", bool(re.search(fr"\n\s+{value} {mode}\b", row)), True)
    check("mask ends", (table[0], table[-1]), ((2, 5), (17, 7)))
    mlab = field(audit.read("mistral", "data/mlab-mux.txt"), "lut_mask", 64)
    audit.reject("LAB mask[0]", (7, 6), check, "LAB mask[0]", mlab[0], table[0])

    # This factorization is specific to the normal LAB; an MLAB changes
    # the permutation, with special treatment for cells 4 and 9.
    def address(pos, slot):
        dx, dy = pos
        y = 85 - dy if slot == 0 else dy
        return origin[0] + dx, origin[1] + y

    fields, locations = {}, {}
    for slot in (0, 5):
        coords = {name: [address(p, slot) for p in positions]
                  for name, positions in dict(modes, lut_mask=table).items()}
        locations[slot] = coords
        fields[slot] = {name: [offset(p) for p in row] for name, row in coords.items()}
    positions = [bit for slot in fields.values() for row in slot.values() for bit in row]
    check("independent observed bits", (len(set(positions)), len(positions)), (150, 150))
    record.update(origin=origin, coordinates=locations)
    return fields


def offset(pos):
    x, y = pos
    if 1628 <= y <= 1635:
        start, first = 0, 1628
    elif 1550 <= y <= 1557:
        start, first = 240, 1550
    else:
        raise ValueError(f"unobserved row: {y}")
    check("column range", 1499 <= x < 1529, True)
    return start + 8 * (x - 1499) + (y - first)


def pins(slot, exchange, reverse):
    def tap(name):
        return f"{slot}.{name}"

    bound = {f"tag[{i}]": tap("AB"[i ^ exchange]) for i in range(2)}
    for i, (port, result) in enumerate((("first", "hit"), ("second", "reject"))):
        _, output, inputs = HALVES[i ^ reverse]
        bound[result] = tap(output)
        bound.update({f"{port}[{j}]": tap(pin) for j, pin in enumerate(inputs)})
    return bound


def verify_pack(package, fields):
    wires = package["bindings"]["wires"]
    sites = {site["name"]: site for site in package["device"]["sites"]}
    for slot, rows in fields.items():
        for i, (half, output, private) in enumerate(HALVES):
            name = f"{slot}.{half}"
            site = sites[name]
            observed = {key: wires[n] for key, n in site["pins"].items()}
            ports = {f"I{n}": f"{slot}.{p}" for n, p in enumerate(("A", "B", *private))}
            check(name + " taps", observed, dict(ports, O=f"{slot}.{output}"))
            for port in observed.values():
                tap = sites[port]
                check("probe " + port, (tap["pad"], list(tap["pins"].values())),
                      (port, [wires.index(port)]))
            check(name + " order", site["params"],
                  [[2 * bit + 1] for bit in rows["lut_mask"][i*32:(i+1)*32]])
            mode = rows[("tmode", "bmode")[i]]
            fixed = [2 * bit for bit in mode]
            fixed.extend(2 * bit + value for bit, value in zip(rows["arith_sel"], (0, 1, 1)))
            check(name + " mode", sorted(site["writes"]), sorted(fixed))


def sample(row):
    return dict(tag=row & 3, first=(row >> 2) & 7, second=row >> 5)


def expected(row, key):
    return dict(hit=int((row & 31) == key), reject=int((row >> 5, row & 3) != (2, 3)))


def decode(image, slot, binding, key, fields):
    check("bytes", len(image), 60)
    word = int.from_bytes(image, "little")
    used = set()

    def read(name):
        positions = fields[slot][name]
        used.update(positions)
        return sum(((word >> p) & 1) << n for n, p in enumerate(positions))

    check("tmode", read("tmode"), 0)
    check("bmode", read("bmode"), 0)
    check("arith_sel", read("arith_sel"), 6)
    truth = read("lut_mask")
    check("outside", (word & ~sum(1 << p for p in used)).bit_count(), 0)
    taps = {binding[f"{port}[{i}]"]: n+i for port, n, width in
            (("tag", 0, 2), ("first", 2, 3), ("second", 5, 3)) for i in range(width)}
    tables = {f"{slot}.{half}": f"{truth >> (32*i) & 0xffffffff:08x}"
              for i, (half, _, _) in enumerate(HALVES)}
    results = []
    for row in range(256):
        values = {}
        for side, (_, output, private) in enumerate(HALVES):
            pins = ("A", "B", *private)
            lane = sum(((row >> taps[f"{slot}.{p}"]) & 1) << i for i, p in enumerate(pins))
            values[f"{slot}.{output}"] = (truth >> (32*side+lane)) & 1
        actual = {port: values[binding[port]] for port in ("hit", "reject")}
        check(f"outputs row {row}", actual, expected(row, key))
        results.append(actual)
    counts = {port: sum(r[port] for r in results) for port in ("hit", "reject")}
    check("output counts", counts, dict(hit=8, reject=248))
    return dict(tables=tables, samples=len(results), counts=counts)


def simulate(kit, key):
    rows = "".join(json.dumps(dict(inputs=sample(i), expect=expected(i, key))) + "\n" for i in range(256))
    output = kit.invoke(kit.out / f"sim-{key}", {TOP: (HERE / TOP).read_bytes(), "inputs.jsonl": rows},
                        [TOP, "-P", f"KEY={key}", "--sim", "inputs.jsonl"])
    summary = json.loads(output.splitlines()[-1])
    check("simulated", summary["checked"], 256)
    return summary


def produce(kit, label, data, binding, key, seed, *options, error=None):
    folder = kit.out / label
    constraint = json.dumps(dict(BINDING, pins=binding)).encode()
    output = kit.invoke(folder, {**data, TOP: (HERE / TOP).read_bytes(), "pins.json": constraint},
                        ["implement", TOP, "-P", f"KEY={key}", "--pins", "pins.json",
                         "--device-data", "data", "--seed", str(seed), "--out", "out", *options],
                        reject=[error] if error else [])
    if error:
        return output
    files = {p.name: p.read_bytes() for p in (folder / "work/out").iterdir()}
    check_bundle(json.loads(output), files, constraint)
    return files


def reconcile(files, observed, seed):
    report = json.loads(files["report.json"])
    check("delivery", (report["resources"], report["seed"], report["switches"], report["timing"]),
          (dict(input=8, output=2, lut=2), seed, 0, "not_verified"))
    layout = json.loads(files["layout.json"])
    bindings = report["device_bindings"]
    tables = {}
    for cell, site in zip(json.loads(files["circuit.json"])["cells"], layout["sites"], strict=True):
        if cell["kind"] == "lut":
            name = bindings["sites"][site]["name"]
            tables[name] = f"{sum(bit << i for i, bit in enumerate(cell['params'])):08x}"
    check("placed masks", tables, observed["tables"])


def faults(audit, record, image, fields):
    binding = BINDING["pins"]
    args = 0, binding, 9, fields
    audit.reject("bytes", 59, decode, image[:-1], *args)
    audit.reject("arith_sel", 0, decode, image[30:] + image[:30], *args)
    audit.reject("outside", 1, decode, image[:-1] + b"\1", *args)
    audit.reject("outputs row 9", dict(hit=1, reject=1), decode, image, 0, binding, 25, fields)
    mask = fields[0]["lut_mask"]

    def flipped(bits):
        raw = bytearray(image)
        for bit in bits:
            raw[bit // 8] ^= 1 << (bit % 8)
        return raw

    # Top address is normally 9. Address inversion moves the one to 22.
    audit.reject("outputs row 9", dict(hit=0, reject=1), decode,
                 flipped([mask[9], mask[22]]), *args)
    audit.reject("outputs row 0", dict(hit=1, reject=1), decode, flipped(mask[:32]), *args)
    found = record["faults"] = []
    for field, addresses in fields[0].items():
        for i, pos in enumerate(addresses):
            try:
                decode(flipped([pos]), *args)
            except Difference as error:
                kind = error.detail["field"]
                if field == "lut_mask":
                    check("behavior", kind.startswith("outputs row "), True)
                else:
                    check("mode", kind, field)
                found.append(dict(field_name=field, index=i, bit=pos, **error.detail))
            else:
                raise ValueError(f"missed {field} bit {pos}")


def exercise(exe, out, record):
    out.mkdir()
    kit = Kit(exe, out, "interpreter")
    audit = Audit()
    record.update(inputs=audit.inputs, rejected=audit.rejections, rbf="not_run", board="not_run")
    fields = reference(audit, record)
    record["simulation"] = {key: simulate(kit, key) for key in KEYS}
    check("example", pins(0, 0, 0), BINDING["pins"])
    direct = {SOURCE: (HERE / "device.toml").read_bytes()}
    receipt = kit.invoke(out / "pack", direct, ["device", "compile", "data", "--out", "out"])
    record["compiled"] = json.loads(receipt)
    check("compiled shape", [record["compiled"][k] for k in ("wires", "sites", "bits")], [20, 24, 480])
    packed = {PACK: (out / "pack/work/out/device.pir.json").read_bytes()}
    verify_pack(json.loads(packed[PACK]), fields)
    runs = record["deliveries"] = []
    images = {}

    def deliver(label, slot, binding, key, seed):
        for kind, data in (("direct", direct), ("packed", packed)):
            name = f"{label}-{key}-{seed}-{kind}"
            files = produce(kit, name, data, binding, key, seed)
            raw = files["image.bit"]
            result = decode(raw, slot, binding, key, fields)
            reconcile(files, result, seed)
            if kind == "direct":
                previous = files
            else:
                for path in ("image.bit", "circuit.json", "layout.json"):
                    check(name + " " + path, files[path] == previous[path], True)
        runs.append(dict(label=label, key=key, seed=seed, taps=binding, **result))
        return raw

    for slot, exchange, reverse in product((0, 5), (0, 1), (0, 1)):
        binding = pins(slot, exchange, reverse)
        label = f"{slot}{exchange}{reverse}"
        for seed, key in product((1, 7, 41), KEYS):
            raw = deliver(label, slot, binding, key, seed)
            check("seed stability", images.setdefault((label, key), raw) == raw, True)
        delta = int.from_bytes(images[label, 9], "little") ^ int.from_bytes(images[label, 25], "little")
        addresses = fields[slot]["lut_mask"]
        index = 9 + exchange + 32 * reverse
        check("KEY delta", delta, (1 << addresses[index]) | (1 << addresses[index + 16]))
    check("distinct payloads", len(set(images.values())), 16)
    check("reference mask", runs[0]["tables"], {"0.top": "00000200", "0.bottom": "fffff7ff"})
    original = images["000", 9]
    faults(audit, record, original, fields)

    rejected = record["producer_errors"] = {}
    pins0 = BINDING["pins"]
    conflict = "no feasible placement and routing"
    wrong = {**pins0, "first[0]": "0.D", "second[0]": "0.C"}
    rejected["crossed"] = produce(kit, "crossed", packed, wrong, 9, 1, error=conflict)
    rejected["split"] = produce(kit, "split", packed, dict(pins0, hit="5.T"), 9, 1, error=conflict)
    pattern = b"{bit=63,value=false}"
    check("shared bit", direct[SOURCE].count(pattern), 2)
    bad = direct[SOURCE].replace(pattern, b"{bit=63,value=true}", 1)
    rejected["reverse"] = produce(kit, "reverse", {SOURCE: bad}, pins0, 9, 1, error=conflict)
    rejected["timing"] = produce(kit, "timing", packed, pins0, 9, 1, "--opt", "balanced-2",
                                 error="no early/late timing scenarios")
    check("restored", deliver("restored", 0, pins0, 9, 1) == original, True)
    record["status"] = "pass"
