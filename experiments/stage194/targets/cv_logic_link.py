"""Check bidirectional H3 data links between two distinct clock branches."""

from itertools import product
import json
from pathlib import Path

from experiments.stage196.harness import Kit, PACK, SOURCE, edit
from experiments.through197.kits.models import check_bundle
from .common import Audit, Difference, check
from .cv_window import B1, B2, HCLK, MUXES, SCLK, rows
from .cyclone import compressed, route_pattern


HERE = Path(__file__).with_name("cv-logic-link")
TOP = "crossing.xum"
BINDING = json.loads((HERE / "pins.json").read_text())
PINS = BINDING["pins"]
REFS = PINS["left_ref"], PINS["right_ref"]
CLOCKS = ("left_tick", "right_tick", "peer_tick")
TCLK = tuple(PINS[name] for name in CLOCKS)
H3 = "H3.014.018.0000", "H3.014.018.0017"
TD = "TD.017.018.0033", "TD.013.018.0007"
# Each direction starts at a GIN output, so its own driver is upstream.
SEND = (("GIN.013.018.0000", "GIN.013.018.0002"),
        ("GIN.016.018.0000", "GIN.016.018.0002"))
RECV = (("GOUT.017.018.0003", "GOUT.017.018.0005"),
        ("GOUT.013.018.0002", "GOUT.013.018.0004"))
ORIGINS = dict(left_tick="left_ref", right_tick="right_ref", peer_tick="right_ref",
               east_rx="west", west_rx="east")


def reference(audit, previous, report):
    # Clock and data selector offsets in the observation file, not the physical die.
    offsets = dict(zip(MUXES, (0, 5, 10, 21)))
    offsets.update(zip(TCLK, (32, 40, 48)))
    offsets.update(zip((H3[0], TD[0], H3[1], TD[1]), (56, 64, 72, 80)))
    offsets.update(zip(RECV[0] + RECV[1], (88, 104, 120, 136)))
    branches = {}
    fixed = {}
    for side in (0, 1):
        fixed[B1[side]] = SCLK[side]
        fixed[B2[side]] = B1[side]
        fixed[HCLK[side].replace("HCLK", "HCLKB")] = HCLK[side]
    for tile, parent in zip(TCLK, (HCLK[0], HCLK[1], HCLK[1])):
        x1 = tile.replace("TCLK", "XCLKB1")
        x2 = tile.replace("TCLK", "XCLKB2A")
        fixed[x2] = x1
        fixed[x1] = parent.replace("HCLK", "HCLKB")
        branches[tile] = x2

    destinations = list(offsets) + list(fixed)
    raw = rows(audit, "r", destinations)
    drivers = rows(audit, "d", destinations)
    loads = rows(audit, "l", destinations + list(REFS + SEND[0] + SEND[1]))
    selectable = audit.read("mistral", "data/sx120f-inv.txt")
    check("programmable inversion", [line for line in selectable.splitlines()
                                      if line.partition(" ")[0] in raw], [])
    with compressed(audit, "driver-models") as stream:
        kinds = {kind for pair in drivers.values() for kind in pair}
        inversion = {}
        for line in stream:
            fields = line.split(maxsplit=4)
            if fields[:2] == ["7", "85"] and fields[2] in kinds:
                inversion[fields[2]] = fields[3]

    arcs = {}
    selectors = {}
    positions = set()
    source = audit.read("mistral", "libmistral/cv-rpats.cc")
    for dst in destinations:
        pattern, *options = raw[dst]
        if dst in fixed:
            check(dst + " fixed", (pattern, options), ("-", ["0:" + fixed[dst]]))
            choices = [fixed[dst]]
        else:
            mode, pair = pattern.split(":")
            x, y = map(int, pair.split("_"))
            values, default, xy = route_pattern(source, int(mode), x, y)
            codes = {values[int(i)]: src for i, src in (item.split(":") for item in options)}
            check(dst + " codes", (len(codes), default in codes), (len(options), False))
            selectors[dst] = dict(offset=offsets[dst], positions=xy, default=default,
                                  pattern=int(mode), codes=codes)
            positions.update(xy)
            if dst in MUXES:
                group = previous[dst]
                check(dst + " same sources", {v: k for k, v in codes.items()}, group["sources"])
                check(dst + " default", default, group["default"])
            if dst in SCLK:
                choices = [REFS[SCLK.index(dst)]]
            elif dst in HCLK:
                choices = list(B2)
            elif dst in TCLK:
                choices = [branches[dst]]
            elif dst in H3:
                choices = list(SEND[H3.index(dst)])
            elif dst in TD:
                choices = [H3[TD.index(dst)]]
            else:
                choices = [TD[0 if dst in RECV[0] else 1]]
        for src in choices:
            if dst not in fixed:
                check(dst + " source", src in codes.values(), True)
            links = [int(item.split(":")[2]) for item in loads[src][6:]
                     if item.split(":")[1:2] == [dst]]
            check(f"{src} -> {dst} electrical load", len(links), 1)
            kind = drivers[dst][links[0]]
            is_negative = dst.startswith(("SCLK.", "SCLKB2.", "HCLK.", "XCLKB", "TCLK."))
            check(dst + " polarity", inversion[kind], "i" if is_negative else "n")
            arcs[src, dst] = dict(driver=kind, invert=is_negative)
    check("unique CRAM positions", len(positions), 138)
    check("arcs", len(arcs), 31)
    report.update(selectors=selectors, fixed=fixed,
                  links=[dict(src=src, dst=dst, **info) for (src, dst), info in arcs.items()])
    return Reader(selectors, fixed, arcs)


class Reader:
    def __init__(self, selectors, fixed, arcs):
        self.selectors = selectors
        self.fixed = fixed
        self.arcs = arcs
        self.fields = {dst: ((1 << len(group["positions"])) - 1) << group["offset"]
                       for dst, group in selectors.items()}

    def verify_pack(self, data):
        graph = data["graph"]
        wires = data["bindings"]["wires"]
        seen = set()
        for src, edges in zip(wires, graph["edges"], strict=True):
            for edge in edges:
                dst = wires[edge["to"]]
                pair = src, dst
                check("duplicate hop", pair in seen, False)
                seen.add(pair)
                check(dst + " phase", edge["invert"], self.arcs[pair]["invert"])
                expected = []
                if dst in self.selectors:
                    group = self.selectors[dst]
                    code, = [key for key, name in group["codes"].items() if name == src]
                    expected = [2 * (group["offset"] + n) + ((code >> n) & 1)
                                for n in range(len(group["positions"]))]
                start = edge["start"]
                check(str(pair), sorted(graph["writes"][start:start + edge["count"]]), expected)
        check("all directions", sorted(seen), sorted(self.arcs))

    def decode(self, image, pins):
        check("length", len(image), 19)
        word = int.from_bytes(image, "little")
        check("padding", word & ~sum(self.fields.values()), 0)
        upstream = dict(self.fixed)
        for dst, field in self.selectors.items():
            code = (word & self.fields[dst]) >> field["offset"]
            if code == field["default"]:
                continue
            if code not in field["codes"]:
                raise Difference(dst + " code", code, "known selector")
            upstream[dst] = field["codes"][code]
        paths = {}
        traversed = set()
        for endpoint, entry in ORIGINS.items():
            path = [pins[endpoint]]
            parity = False
            while path[-1] in upstream:
                dst = path[-1]
                src = upstream[dst]
                if (src, dst) not in self.arcs:
                    raise Difference(dst + " outside", src, "projected route")
                parity ^= self.arcs[src, dst]["invert"]
                traversed.add((src, dst))
                path.append(src)
            check(endpoint + " origin", path[-1], pins[entry])
            check(endpoint + " parity", parity, False)
            paths[endpoint] = list(reversed(path))
        check("unused selections", sorted(set(upstream) - {dst for _, dst in traversed}), [])
        check("unique hops", len(traversed), 25)
        check("shared tree", paths["right_tick"][:6], paths["peer_tick"][:6])
        check("branch point", paths["right_tick"][5], "HCLKB.016.018.0000")
        for row in range(16):
            stimulus = {pins[port]: row >> i & 1 for i, port in
                        enumerate(("west", "east", "left_ref", "right_ref"))}
            for name, path in paths.items():
                level = stimulus[path[0]]
                for edge in zip(path, path[1:]):
                    level ^= self.arcs[edge]["invert"]
                check(f"{name} row {row}", level, stimulus[pins[ORIGINS[name]]])
        return paths


def produce(kit, name, data, pins, seed, *args, design=None, error=None):
    folder = kit.out / name
    binding = json.dumps(dict(BINDING, pins=pins)).encode()
    inputs = {**data, "pins.json": binding, TOP: design or (HERE / TOP).read_bytes()}
    output = kit.invoke(folder, inputs, ["implement", TOP, "--pins", "pins.json",
                                       "--device-data", "data", "--seed", str(seed),
                                       "--out", "out", *args], reject=[error] if error else [])
    if error:
        return output
    files = {p.name: p.read_bytes() for p in (folder / "work/out").iterdir()}
    report = json.loads(output)
    check_bundle(report, files, binding)
    check("delivery", [report[k] for k in ("seed", "switches", "unknown_switch_delays", "timing")],
          [seed, 25, 25, "not_verified"])
    return files


def reconcile(files, paths):
    layout = json.loads(files["layout.json"])
    data = json.loads(files["report.json"])["device_bindings"]
    edges = {(s["from"], s["index"]): s for s in data["switches"]}
    wires = data["wires"]
    pairs = set()
    for hops in layout["routes"].values():
        for hop in hops:
            record = edges[tuple(hop)]
            pairs.add((wires[record["from"]], wires[record["to"]]))
    active = {pair for path in paths.values() for pair in zip(path, path[1:])}
    check("routed hops", sorted(pairs), sorted(active))


def faults(audit, report, reader, image):
    audit.reject("length", 18, reader.decode, image[:-1], PINS)
    record = report["bit_flips"] = []
    for bit in range(152):
        changed = bytearray(image)
        changed[bit // 8] ^= 1 << (bit % 8)
        try:
            reader.decode(changed, PINS)
        except Difference as err:
            check("padding vs field", err.detail["field"] == "padding",
                  not any(field & (1 << bit) for field in reader.fields.values()))
            record.append(dict(bit=bit, **err.detail))
        else:
            raise ValueError(f"missed bit {bit}")
    # All these selectors have legal source slots; none meets the original request.
    for offset, value, field, wrong in (
        (8, 128, TD[0] + " outside", SEND[1][1]),
        (7, 20, "east_rx origin", SEND[0][1]),
        (0, 0x10401882, "left_tick origin", REFS[1]),
    ):
        raw = bytearray(image)
        if offset:
            raw[offset] = value
        else:
            raw[:4] = value.to_bytes(4, "little")
        audit.reject(field, wrong, reader.decode, raw, PINS)


def exercise(exe, out, previous, report):
    out.mkdir()
    kit = Kit(exe, out, "interpreter")
    audit = Audit()
    report.update(inputs=audit.inputs, rejected=audit.rejections, board="not_run", rbf="not_run")
    reader = reference(audit, previous, report)
    direct = {SOURCE: (HERE / "device.toml").read_bytes()}
    receipt = kit.invoke(out / "pack", direct, ["device", "compile", "data", "--out", "out"])
    report["compiled"] = json.loads(receipt)
    packed = {PACK: (out / "pack/work/out/device.pir.json").read_bytes()}
    reader.verify_pack(json.loads(packed[PACK]))
    vectors = []
    for levels in product((0, 1), repeat=4):
        inputs = dict(zip(("west", "east", "left_ref", "right_ref"), levels))
        vectors.append(json.dumps(dict(inputs=inputs, expect={k: inputs[v] for k, v in ORIGINS.items()})))
    log = kit.invoke(out / "sim", {TOP: (HERE / TOP).read_bytes(), "samples.jsonl": "\n".join(vectors)+"\n"},
                     [TOP, "--sim", "samples.jsonl"])
    report["sim"] = json.loads(log.splitlines()[-1])
    check("source rows", report["sim"]["checked"], 16)
    runs = report["deliveries"] = []
    images = {}

    def deliver(label, binding, seed):
        for mode, data in (("direct", direct), ("packed", packed)):
            key = f"{label}-{seed}-{mode}"
            files = produce(kit, key, data, binding, seed)
            image = files["image.bit"]
            paths = reader.decode(image, binding)
            reconcile(files, paths)
            if mode == "direct":
                original = files
            else:
                for part in ("layout.json", "image.bit", "circuit.json"):
                    check(key + " " + part, original[part] == files[part], True)
        runs.append(dict(label=label, seed=seed, pins=binding, paths=paths, image=image.hex()))
        return image

    for west, east, left, right, swap in product((0, 1), repeat=5):
        label = f"{west}{east}{left}{right}{swap}"
        binding = dict(PINS, west=SEND[0][west], east=SEND[1][east],
                       west_rx=RECV[1][left], east_rx=RECV[0][right],
                       left_ref=REFS[swap], right_ref=REFS[1-swap])
        for seed in (1, 7, 41):
            image = deliver(label, binding, seed)
            check("seed stability", images.setdefault(label, image) == image, True)
    check("distinct configurations", len(set(images.values())), 32)
    original = images["00000"]
    check("reference selectors", original.hex(), "8208c200202020800a12140006000008200000")
    faults(audit, report, reader, original)
    conflict = "no feasible placement and routing"
    errors = report["producer_errors"] = {}
    design = edit((HERE / TOP).read_text(), "peer_tick = right_ref", "peer_tick = left_ref")
    errors["clocks"] = produce(kit, "clocks", packed, PINS, 1, design=design, error=conflict)
    begin = 'from = "H3.014.018.0000"\nto = "TD.017.018.0033"'
    broken = edit(direct[SOURCE].decode(), begin, 'from = "TD.017.018.0033"\nto = "H3.014.018.0000"')
    errors["reverse"] = produce(kit, "reverse", {SOURCE: broken}, PINS, 1, error=conflict)
    where = 'to = "XCLKB1.017.018.0000"\ninvert = true'
    broken = edit(direct[SOURCE].decode(), where, where.replace("true", "false"))
    errors["polarity"] = produce(kit, "polarity", {SOURCE: broken}, PINS, 1, error=conflict)
    text = direct[SOURCE].decode()
    tight = edit(text, "h3=2", "h3=1")
    errors["capacity"] = produce(kit, "capacity", {SOURCE: tight}, PINS, 1,
                                 error="pool h3 capacity 1, used 1, requested 1")
    empty = edit(text, "pools = { h3=2 }\n", "").replace("claims = { h3=1 }\n", "")
    errors["empty"] = produce(kit, "empty", {SOURCE: empty}, PINS, 1, "--opt", "timing-3",
                              error="no available resource pool or applicable timing target")
    errors["timing"] = produce(kit, "timing", packed, PINS, 1, "--opt", "timing-3",
                               error="no early/late timing scenarios")
    ranking = json.loads(errors["timing"].splitlines()[-1].removeprefix(
        "E_IMPLEMENT: no eligible candidate: "))
    check("unscored", (ranking["winner"], ranking["witness"], ranking["available"]),
          (None, None, {"h3": 2}))
    check("verified routes", len(ranking["candidates"]), 1)
    for candidate in ranking["candidates"]:
        check("both H3 tracks", candidate["occupied"], {"h3": 2})
        check("no score", candidate["score"], None)
        check("missing corners", any("no early/late timing scenarios" in r
                                     for r in candidate["rejected"]), True)
    check("restored", deliver("restored", PINS, 1) == original, True)
    report["status"] = "pass"
