"""Read two independent directed crossings from raw XC7 frame segments."""

from itertools import product
import json
from pathlib import Path

from experiments.stage196.harness import Kit, PACK, SOURCE
from experiments.through197.kits.models import check_bundle
from . import artix
from .common import Audit, Difference, check
from .xc7_transfer import WORDS, ecc


HERE = Path(__file__).with_name("xc7-link")
TOP = "peer_alarm.xum"
PINS = json.loads((HERE / "pins.json").read_text())
SEGMENT = 38 * WORDS.size
# Side, INT/CLB row, configuration base, first word, grid row and clock region.
ENDS = (("north", 50, 0x100, 0, 103, "X0Y1"), ("south", 49, 0x400100, 99, 105, "X0Y0"))
BRIDGE = "BRKH_INT_X2Y49"


def pairs(links, left, right):
    delta = [right[k] - left[k] for k in ("grid_x", "grid_y")]
    row, = [r for r in links if r["tile_types"] == [left["type"], right["type"]]
            and r["grid_deltas"] == delta]
    return row["wire_pairs"]


def direction(pips, tile, source, sink, arrow="->>"):
    name = tile + "." + source + arrow + sink
    pip = pips[name]
    check(name, (pip["src_wire"], pip["dst_wire"], pip["can_invert"],
                 pip["is_directional"], pip["is_pseudo"]), (source, sink, "0", "1", "0"))
    return pip["src_to_dst"]["delay"]


def reference(audit, report):
    def read(path):
        return audit.read("xray", "artix7/" + path)

    part = artix.part_record(read)
    artix.part_id(part)
    grid = json.loads(read("xc7a50t/tilegrid.json"))
    links = json.loads(read("xc7a50t/tileconn.json"))
    clb = json.loads(read("tile_type_CLBLL_L.json"))
    fixed = dict(row.split() for row in read("ppips_clbll_l.db").splitlines())
    logic = dict(row.split() for row in read("segbits_clbll_l.db").splitlines()
                 if ".ALUT.INIT[" in row)
    switches = [row.split() for row in read("segbits_int_l.db").splitlines()]
    check("INT selector entries", len(switches), 3636)
    routing = json.loads(read("tile_type_INT_L.json"))["pips"]
    crossing = json.loads(read("tile_type_BRKH_INT.json"))["pips"]
    bridges = dict(row.split() for row in read("ppips_brkh_int.db").splitlines())
    boundary = grid[BRIDGE]
    check("boundary", (boundary["type"], boundary["grid_x"], boundary["grid_y"]),
          ("BRKH_INT", 11, 104))
    taps, ports, tables, edges, selectors, aliases = {}, {}, {}, {}, [], {}
    for side, y, base, word, row, region in ENDS:
        columns = part["global_clock_regions"][{"north": "top", "south": "bottom"}[side]]
        check(side + " frames", columns["rows"]["0"]["configuration_buses"]["CLB_IO_CLK"]
              ["configuration_columns"]["2"]["frame_count"], 36)
        name, switch = f"CLBLL_L_X2Y{y}", f"INT_L_X2Y{y}"
        left, right = grid[name], grid[switch]
        for tile, x, count in ((left, 10, 36), (right, 11, 28)):
            check(side + " grid", (tile["grid_x"], tile["grid_y"], tile["clock_region"],
                                   tile["prohibited_sites"]), (x, row, region, []))
            check(side + " frame geometry", tile["bits"]["CLB_IO_CLK"],
                  dict(baseaddr=f"0x{base:08x}", offset=word, frames=count, words=2))
        prefix = switch + "."
        for bridge_wire, edge in pairs(links, boundary, right):
            if bridge_wire.startswith(("BRKH_INT_NR1BEG0", "BRKH_INT_SL1END0")):
                check(bridge_wire + " duplicate", bridge_wire in aliases, False)
                aliases[bridge_wire] = prefix + edge
        join = dict(pairs(links, left, right))
        taps[side] = []
        for slot in clb["sites"]:
            x = slot["x_coord"]
            check("slot order", x, len(taps[side]))
            check(side + " site", left["sites"][f"SLICE_X{x}Y{y}"], "SLICEL")
            site = name + f".X{x}.A6LUT"
            pins = [slot["site_pins"][p]["wire"] for p in ("A1", "A2", "A3", "A4", "A5", "A6", "A")]
            ports[site] = {key: name + "." + pin
                           for key, pin in zip(("I0", "I1", "I2", "I3", "I4", "I5", "O"), pins)}
            ends = []
            for pin in pins:
                drivers = []
                for feature, tag in fixed.items():
                    _, dst, src = feature.split(".")
                    if tag != "always" or pin not in (src, dst):
                        continue
                    direction(clb["pips"], "CLBLL_L", src, dst, "->")
                    sending = pin == pins[-1]
                    check(feature + " direction", src == pin, sending)
                    wire = prefix + join[dst if sending else src]
                    terminal = name + "." + pin
                    edges[(terminal, wire) if sending else (wire, terminal)] = []
                    drivers.append(wire)
                end, = drivers
                ends.append(end)
            taps[side].append((site, ends))
            tables[site] = [artix.address(left["bits"]["CLB_IO_CLK"],
                                         logic[f"CLBLL_L.SLICEL_X{x}.ALUT.INIT[{i:02}]"])[:3]
                            for i in range(64)]
        for feature, *tokens in switches:
            _, dst, src = feature.split(".")
            fields = [artix.address(right["bits"]["CLB_IO_CLK"], t) for t in tokens]
            pair = prefix + src, prefix + dst
            selectors.append((pair, fields))
            launch, arrive = ("SL1BEG0", "NR1END0") if side == "north" else ("NR1BEG0", "SL1END0")
            if ((dst == launch and src in ("LOGIC_OUTS_L8", "LOGIC_OUTS_L12"))
                    or (src == arrive and dst in ("IMUX_L0", "IMUX_L1"))):
                direction(routing, "INT_L", src, dst)
                edges[pair] = fields

    paths = report["bridges"] = []
    for source, sink in (("NR1BEG0", "NR1BEG0_SLOW"), ("SL1END0_SLOW", "SL1END0")):
        a, b = "BRKH_INT_" + source, "BRKH_INT_" + sink
        check("bridge " + source, bridges[f"BRKH_INT.{b}.{a}"], "always")
        delay = direction(crossing, "BRKH_INT", a, b)
        edges[aliases[a], aliases[b]] = []
        paths.append(dict(start=aliases[a], end=aliases[b], source=a, sink=b, raw_delay=delay))
    check("bridge endpoints", [(p["start"], p["end"]) for p in paths], [
        ("INT_L_X2Y49.NR1BEG0", "INT_L_X2Y50.NR1END0"),
        ("INT_L_X2Y50.SL1BEG0", "INT_L_X2Y49.SL1END0"),
    ])
    report["selector_entries"] = len(selectors)
    return Reader(taps, ports, tables, edges, selectors, paths)


def address(far, word, bit):
    index = far - 0x100 if far < 0x400000 else 36 + far - 0x400100
    return index * 3219 + word * 32 + bit - (13 if word > 50 else 0)


def unpack(image):
    check("length", len(image), 2 * SEGMENT)
    data = set()
    for region, (side, _, base, start, _, _) in enumerate(ENDS):
        segment = image[region * SEGMENT:(region + 1) * SEGMENT]
        check(side + " padding", segment[-808:].count(0), 808)
        for minor, frame in enumerate(WORDS.iter_unpack(segment[:-808])):
            check(f"{side} ECC {minor}", frame[50] & 0x1fff, ecc(frame))
            for word, value in enumerate(frame):
                if word not in (start, start + 1):
                    check(side + " outside", bool(value >> 13 if word == 50 else value), False)
                    continue
                while value:
                    pos = (value & -value).bit_length() - 1
                    data.add((base + minor, word, pos))
                    value &= value - 1
    return data


def toggle(image, *changes):
    damaged = bytearray(image)
    for far, word, bit in changes:
        offset = ((far - 0x100) * WORDS.size if far < 0x400000 else
                  SEGMENT + (far - 0x400100) * WORDS.size)
        values = list(WORDS.unpack_from(damaged, offset))
        values[word] ^= 1 << bit
        values[50] = ecc(values)
        WORDS.pack_into(damaged, offset, *values)
    return damaged


class Reader:
    def __init__(self, taps, ports, tables, edges, selectors, paths):
        self.taps, self.ports, self.tables, self.edges = taps, ports, tables, edges
        self.selectors = [(pair, {entry[:3] for entry in bits if entry[3]},
                           {entry[:3] for entry in bits if not entry[3]}) for pair, bits in selectors]
        self.paths = paths

    def verify_pack(self, pack):
        bindings = pack["bindings"]
        wires = bindings["wires"]
        check("logic quota", bindings["pools"], {"xc7a35t_lut6": 20800})
        for site in pack["device"]["sites"]:
            name = site["name"]
            if site["kind"] != "lut":
                pin, = site["pins"].values()
                check(name + " tap", (site["pad"], wires[pin]), (name, name))
                continue
            check(name + " pins", {key: wires[value] for key, value in site["pins"].items()},
                  self.ports[name])
            check(name + " addresses", site["params"], [[2 * address(*pos) + 1]
                                                        for pos in self.tables[name]])
        graph = pack["graph"]
        checked = set()
        for wire, outgoing in zip(wires, graph["edges"], strict=True):
            for edge in outgoing:
                pair = wire, wires[edge["to"]]
                check("direction", (pair in checked, edge["invert"]), (False, False))
                begin = edge["start"]
                actual = graph["writes"][begin:begin + edge["count"]]
                check(str(pair), sorted(actual),
                      sorted(2 * address(far, word, bit) + value for far, word, bit, value in self.edges[pair]))
                checked.add(pair)
        check("available switches", len(checked), len(self.edges))

    def pins(self, north, south):
        pins = {}
        for side, sender in (("north", north), ("south", south)):
            src, sink = self.taps[side][sender][1], self.taps[side][1-sender][1]
            pins.update({f"{side}[{i}]": src[i] for i in range(6)})
            for label, index in (("enable", 0), ("ack", 1), ("alarm", 6)):
                pins[f"{side}_{label}"] = sink[index]
        return pins

    def decode(self, image, pins, code):
        data = unpack(image)
        active = [(a, b) for (a, b), ones, zeros in self.selectors
                  if ones <= data and not zeros.intersection(data)]
        check("INT selections", len(active), 4)
        upstream = {dst: src for src, dst in active}
        check("unique selections", len(upstream), 4)
        upstream.update({path["end"]: path["start"] for path in self.paths})
        actual, behavior, traces = {}, {}, []
        for side, remote, ok in (("north", "south", code), ("south", "north", 21)):
            sink, inp = next(s for s in self.taps[side] if s[1][-1] == pins[side + "_alarm"])
            check(sink + " qualifiers", inp[:2], [pins[side + "_enable"], pins[side + "_ack"]])
            path = [inp[2]]
            for _ in range(3):
                path.append(upstream.get(path[-1]))
            source, out = next(s for s in self.taps[remote] if s[1][0] == pins[remote + "[0]"])
            check(side + " origin", path[-1], out[-1])
            check(source + " status wires", out[:6], [pins[f"{remote}[{i}]"] for i in range(6)])
            traces.append([source, *reversed(path), sink])
            for site in (source, sink):
                actual[site] = sum((pos in data) << n for n, pos in enumerate(self.tables[site]))
            results = []
            for row in range(256):
                state, controls = divmod(row, 4)
                alarm = int(state != ok and controls == 1)
                status = (actual[source] >> state) & 1
                for spare in range(8):
                    addr = controls + 4 * status + 8 * spare
                    received = (actual[sink] >> addr) & 1
                    check(f"{side} row {row} spare {spare}", received, alarm)
                results.append(received)
            behavior[side] = results
            check(source, actual[source], ((1 << 64) - 1) ^ (1 << ok))
            check(sink, actual[sink], 0x2020202020202020)
        check("programmed bits", len(data), 154)
        for up, down in product(range(256), repeat=2):
            # Both traces must operate on the same image, including mixed alarms.
            check("simultaneous", (behavior["north"][up], behavior["south"][down]),
                  (up // 4 != code and up % 4 == 1, down // 4 != 21 and down % 4 == 1))
        return dict(paths=traces, active=active, tables={s: f"{t:016x}" for s, t in actual.items()},
                    simultaneous=65536, spare_cases=4096)


def simulate(kit, code):
    vectors = []
    for n in range(256):
        south, ctl_n = divmod(n, 4)
        north, ctl_s = divmod(255 - n, 4)
        inputs = dict(south=south, north=north, south_enable=ctl_s & 1, south_ack=ctl_s >> 1,
                      north_enable=ctl_n & 1, north_ack=ctl_n >> 1)
        expect = dict(north_alarm=int(ctl_n == 1 and south != code),
                      south_alarm=int(ctl_s == 1 and north != 21))
        vectors.append(json.dumps(dict(inputs=inputs, expect=expect)))
    vectors.append(json.dumps(dict(inputs=dict(north=21, south=9, north_enable=1, north_ack=0,
                                               south_enable=1, south_ack=0),
                                   expect=dict(north_alarm=int(code != 9), south_alarm=0))))
    output = kit.invoke(kit.out / f"sim-{code}", {TOP: (HERE / TOP).read_bytes(),
                        "vectors.jsonl": "\n".join(vectors) + "\n"},
                        [TOP, "-P", f"SOUTH_OK={code}", "--sim", "vectors.jsonl"])
    summary = json.loads(output.splitlines()[-1])
    check("source samples", summary["checked"], len(vectors))
    return summary


def produce(kit, label, data, pins, code, seed, *options, error=None):
    folder = kit.out / label
    binding = json.dumps(dict(PINS, pins=pins)).encode()
    log = kit.invoke(folder, {**data, TOP: (HERE / TOP).read_bytes(), "pins.json": binding},
                     ["implement", TOP, "-P", f"SOUTH_OK={code}", "--device-data", "data",
                      "--pins", "pins.json", "--seed", str(seed), "--out", "out", *options],
                     reject=[error] if error else [])
    if error:
        return log
    files = {p.name: p.read_bytes() for p in (folder / "work/out").iterdir()}
    check_bundle(json.loads(log), files, binding)
    return files


def reconcile(files, decoded, seed):
    report = json.loads(files["report.json"])
    check("resources", report["resources"], dict(input=16, output=2, lut=4))
    check("seed", report["seed"], seed)
    check("timing", (report["timing"], report["switches"], report["unknown_switch_delays"]),
          ("not_verified", 28, 28))
    circuit = json.loads(files["circuit.json"])
    layout = json.loads(files["layout.json"])
    bindings = report["device_bindings"]
    tables = {}
    for cell, index in zip(circuit["cells"], layout["sites"], strict=True):
        if cell["kind"] == "lut":
            name = bindings["sites"][index]["name"]
            truth = sum(value << i for i, value in enumerate(cell["params"]))
            tables[name] = f"{truth:016x}"
    check("placed tables", tables, decoded["tables"])
    switches = {(s["from"], s["index"]): s for s in bindings["switches"]}
    wires = bindings["wires"]
    routes = []
    for hops in layout["routes"].values():
        edges = []
        for hop in hops:
            edge = switches[tuple(hop)]
            if edge["writes"] or edge["name"].startswith(BRIDGE + "."):
                edges.append((wires[edge["from"]], wires[edge["to"]]))
        if edges:
            routes.append(sorted(edges))
    expected = [sorted(zip(path[1:4], path[2:5])) for path in decoded["paths"]]
    check("crossing chains", sorted(routes), sorted(expected))


def faults(reader, audit, record, image, decoded):
    args = PINS["pins"], 9
    audit.reject("length", len(image) - 404, reader.decode, image[:36*404] + image[37*404:], *args)
    audit.reject("north padding", 807, reader.decode, image[:SEGMENT-1] + b"\x01" + image[SEGMENT:], *args)
    audit.reject("north outside", True, reader.decode, image[SEGMENT:] + image[:SEGMENT], *args)
    audit.reject("INT selections", 5, reader.decode, toggle(image, (0x40010e, 99, 7)), *args)
    audit.reject("north origin", "INT_L_X2Y49.LOGIC_OUTS_L8", reader.decode,
                 toggle(image, (0x40010d, 99, 7), (0x40010e, 99, 7)), *args)
    record["faults"] = []
    for category, positions in (("INIT", [p for table in reader.tables.values() for p in table]),
                                ("switch", [pos[:3] for pair in decoded["active"]
                                            for pos in reader.edges[pair]])):
        for pos in positions:
            try:
                reader.decode(toggle(image, pos), *args)
            except Difference as error:
                field = error.detail["field"]
                if category == "INIT":
                    check("behavioral discrepancy", " row " in field, True)
                else:
                    check("routing discrepancy", field in ("INT selections", "north origin", "south origin"), True)
                record["faults"].append(dict(category=category, at=pos, **error.detail))
            else:
                raise ValueError(f"missed {category} bit at {pos}")
    check("fault count", len(record["faults"]), 270)


def exercise(exe, out, report):
    out.mkdir()
    kit = Kit(exe, out, "interpreter")
    audit = Audit()
    report.update(inputs=audit.inputs, rejected=audit.rejections, full_image="not_run", board="not_run")
    reader = reference(audit, report)
    report["simulation"] = {code: simulate(kit, code) for code in (9, 41)}
    direct = {SOURCE: (HERE / "device.toml").read_bytes()}
    receipt = json.loads(kit.invoke(out / "pack", direct, ["device", "compile", "data", "--out", "out"]))
    report["compile"] = receipt
    check("package", [receipt[k] for k in ("wires", "sites", "switches", "bits")],
          [60, 32, 38, 231768])
    packed = {PACK: (out / "pack/work/out/device.pir.json").read_bytes()}
    reader.verify_pack(json.loads(packed[PACK]))
    runs = report["deliveries"] = []
    images = {}

    def deliver(label, pins, code, seed):
        for mode, data in (("direct", direct), ("packed", packed)):
            name = f"{label}-{code}-{seed}-{mode}"
            files = produce(kit, name, data, pins, code, seed)
            image = files["image.bit"]
            result = reader.decode(image, pins, code)
            reconcile(files, result, seed)
            if mode == "direct":
                before = files
            else:
                for key in ("image.bit", "layout.json", "circuit.json"):
                    check(name + " " + key, before[key] == files[key], True)
        runs.append(dict(label=label, code=code, seed=seed, pins=pins, **result))
        return image

    check("example", reader.pins(0, 0), PINS["pins"])
    for north, south in product((0, 1), repeat=2):
        label = f"{north}{south}"
        pins = reader.pins(north, south)
        for seed in (1, 7, 41):
            for code in (9, 41):
                image = deliver(label, pins, code, seed)
                check("same seed content", images.setdefault((label, code), image) == image, True)
            frame = 0x400100 + (28 if south else 34)
            check("only the changed rows", sorted(unpack(images[label, 9]) ^ unpack(images[label, 41])),
                  [(frame, 99, 7), (frame, 99, 15)])
    check("distinct payloads", len(set(images.values())), 8)
    original = images["00", 9]
    faults(reader, audit, report, original, runs[0])
    pins = PINS["pins"]
    rejected = report["producer_errors"] = {}
    src, dst = b"INT_L_X2Y49.NR1BEG0", b"INT_L_X2Y50.NR1END0"
    bridge = b'from="' + src + b'", to="' + dst + b'"'
    reverse = b'from="' + dst + b'", to="' + src + b'"'
    check("unique bridge", direct[SOURCE].count(bridge), 1)
    broken = {SOURCE: direct[SOURCE].replace(bridge, reverse)}
    rejected["reversed"] = produce(kit, "reversed", broken, pins, 9, 1,
                                   error="no feasible placement and routing")
    wrong = dict(pins, south_enable=pins["north_enable"], north_enable=pins["south_enable"])
    rejected["pin_swap"] = produce(kit, "pin_swap", packed, wrong, 9, 1,
                                   error="no feasible placement and routing")
    rejected["timing"] = produce(kit, "timing", direct, pins, 9, 1, "--opt", "timing-3",
                                 error="no early/late timing scenarios")
    check("rollback", deliver("restored", pins, 9, 1) == original, True)
    report["status"] = "pass"
