"""Compare native RAMB18 address cascades, mode fields and INIT planes to X-Ray."""

import json
from pathlib import Path

from experiments.stage196.harness import Kit, PACK, SOURCE
from experiments.through197.kits.models import check_bundle
from . import artix
from .common import Audit, check
from .xc7_link import direction, pairs
from .xc7_transfer import WORDS, ecc


HERE = Path(__file__).with_name("xc7-storage")
TOP = "line_store.xum"
PINS = json.loads((HERE / "pins.json").read_text())
KIND = "ram_hold_1024x18:we-high:mask-none"
SITES = ("BRAM_L_X6Y0", "BRAM_L_X6Y5", "BRAM_L_X6Y10")
LOWER, CENTER, UPPER = SITES
CHOICES = {"local": [CENTER] * 10, "lower": [LOWER] * 10,
           "upper": [UPPER] * 10, "mixed": [LOWER] * 5 + [UPPER] * 5}
CLB, RAM = 0x400300, 0xC00000
SEGMENTS = ((CLB, 28), (RAM, 128))
BITS = 1024 * 18


def position(far, word, bit):
    # Both windows end before the ECC field in word 50.
    check("word", word < 50, True)
    n = far - CLB if far < RAM else far - RAM + 28
    return n * 3219 + 32 * word + bit


def decode_bytes(image):
    check("length", len(image), 64640)
    frames = WORDS.iter_unpack(image)
    data = set()
    for base, count in SEGMENTS:
        for minor in range(count):
            far = base + minor
            words = next(frames)
            check(f"ECC {far:08x}", words[50] & 8191, ecc(words))
            for word, raw in enumerate(words):
                value = raw if word != 50 else raw & ~8191
                while value:
                    bit = (value & -value).bit_length() - 1
                    data.add((far, word, bit))
                    value &= value - 1
        for _ in range(2):
            check("padding", any(next(frames)), False)
    return data


def toggle(image, *locations, repair=True):
    copy = bytearray(image)
    for far, word, bit in locations:
        offset = WORDS.size * (far - CLB if far < RAM else 30 + far - RAM)
        words = list(WORDS.unpack_from(copy, offset))
        words[word] ^= 1 << bit
        if repair:
            words[50] = ecc(words)
        WORDS.pack_into(copy, offset, *words)
    return copy


def slot(row, lane):
    # Independent of the mode offsets: UG473 INIT and INITP attribute numbers.
    group, within = divmod(lane, 9)
    if within == 8:
        attr, index = divmod(row * 2 + group, 256)
        return f"INITP_{attr:02X}[{index:03d}]"
    attr, index = divmod(row * 16 + group * 8 + within, 256)
    return f"INIT_{attr:02X}[{index:03d}]"


def memory_positions(read, memory):
    table = {}
    for key, token in map(str.split, read("segbits_bram_l.block_ram.db").splitlines()):
        if key.startswith("BRAM_L.RAMB18_Y1."):
            far, word, bit, sign = artix.address(memory, token)
            check(key + " polarity", sign, 1)
            table[key.split(".")[-1]] = (far, word, bit)
    check("RAMB18 positions", (len(table), len(set(table.values()))), (BITS, BITS))
    positions = [[table[slot(row, lane)] for lane in range(18)] for row in range(1024)]
    check("last two positions", positions[-1][-2:], [(RAM + 127, 19, 31), (RAM + 127, 17, 31)])
    # Measure whether one strided group is sufficient. No production offsets
    # are synthesized here; this compares 18,432 independent database entries.
    first = [position(*loc) for row in positions[:8] for loc in row]
    for i, group in enumerate(positions):
        check(f"repeated group at row {i}", [position(*loc) for loc in group],
              [first[(i % 8) * 18 + j] + 3219 * (i // 8) for j in range(18)])
    return positions


def io_wires(site):
    pins = site["site_pins"]

    def wire(pin):
        return CENTER + "." + pins[pin]["wire"]

    names = dict(CLK=wire("CLKARDCLK"), EN=wire("ENARDEN"), WE="WEA_TIED")
    for i in range(10):
        names[f"A{i}"] = wire(f"ADDRARDADDR{i+4}")
    for i in range(18):
        lane, bit = divmod(i, 9)
        for prefix, io in (("D", "I"), ("Q", "O")):
            pin = f"D{io}PAD{io}P{lane}" if bit == 8 else f"D{io}AD{io}{8 * lane + bit}"
            names[f"{prefix}{i}"] = wire(pin)
    return names


def reference(audit, report):
    def read(path):
        return audit.read("xray", "artix7/" + path)

    part = artix.part_record(read)
    artix.part_id(part)
    buses = part["global_clock_regions"]["bottom"]["rows"]["0"]["configuration_buses"]
    for bus, column, count in (("CLB_IO_CLK", "6", 28), ("BLOCK_RAM", "0", 128)):
        check(bus, buses[bus]["configuration_columns"][column]["frame_count"], count)
    grid = json.loads(read("xc7a50t/tilegrid.json"))
    links = json.loads(read("xc7a50t/tileconn.json"))
    tile = json.loads(read("tile_type_BRAM_L.json"))
    for index, loc in enumerate(SITES):
        row = grid[loc]
        check(loc, (row["type"], row["grid_x"], row["grid_y"], row["prohibited_sites"]),
              ("BRAM_L", 19, 155 - 5 * index, []))
        for bus, far, frames in (("CLB_IO_CLK", CLB, 28), ("BLOCK_RAM", RAM, 128)):
            check(loc + " " + bus, row["bits"][bus],
                  dict(baseaddr=f"0x{far:08X}", frames=frames, offset=index * 10, words=10))
    site, = [s for s in tile["sites"] if s["type"] == "RAMB18E1"]
    check("upper site", (site["y_coord"], grid[CENTER]["sites"]["RAMB18_X0Y3"]), (1, "RAMB18E1"))
    ports = io_wires(site)
    config = {name: labels for name, *labels in map(str.split, read("segbits_bram_l.db").splitlines())}
    fixed = dict(line.split() for line in read("ppips_bram_l.db").splitlines())

    def fields(loc, name):
        tile = grid[loc]["bits"]["CLB_IO_CLK"]
        return {t[:3]: t[3] for token in config["BRAM_L." + name]
                for t in [artix.address(tile, token)]}

    mode = {}
    for key in ("IN_USE", "READ_WIDTH_A_18", "WRITE_WIDTH_A_18", "WRITE_MODE_A_NO_CHANGE",
                "ZINV_ENARDEN", "ZINV_CLKARDCLK"):
        mode.update(fields(CENTER, "RAMB18_Y1." + key))
    for key in ("DOA_REG", "FIFO_MODE", "SDP_READ_WIDTH_36", "SDP_WRITE_WIDTH_36",
                "WRITE_MODE_A_READ_FIRST"):
        (loc, enabled), = fields(CENTER, "RAMB18_Y1." + key).items()
        mode[loc] = 1 - enabled
    check("A controls", (len(mode), sum(mode.values())), (16, 7))

    edges, options = {}, []
    transmit = {loc: fields(loc, "CASCOUT_ARD_ACTIVE") for loc in (LOWER, UPPER)}
    adjacent = {loc: dict(pairs(links, grid[CENTER], grid[loc])) for loc in transmit}
    for i in range(10):
        target = f"BRAM_ADDRARDADDRU{i + 5}"
        local = f"BRAM_IMUX_ADDRARDADDRU{i + 5}"
        pin = site["site_pins"][f"ADDRARDADDR{i+4}"]["wire"]
        check(pin, fixed["BRAM_L." + pin + "." + target], "always")
        direction(tile["pips"], "BRAM_L", target, pin)
        edges[CENTER + "." + target, ports[f"A{i}"]] = {}
        choices = {}
        for loc in SITES:
            prefix = loc + "."
            direction(tile["pips"], "BRAM_L", local, target, "->")
            selection = fields(loc, target + "." + local)
            edges[prefix + local, prefix + target] = selection
            if loc == CENTER:
                choices[loc] = selection
                continue
            side = "BOT" if loc == LOWER else "TOP"
            source = f"BRAM_CASCIN{side}_ADDRARDADDRU{i+5}"
            output = adjacent[loc][source]
            check(source + " neighbor", output, f"BRAM_CASCOUT_ADDRARDADDRU{i+5}")
            check(output, fixed["BRAM_L." + output + "." + target], "always")
            direction(tile["pips"], "BRAM_L", target, output)
            direction(tile["pips"], "BRAM_L", source, target, "->")
            choices[loc] = fields(CENTER, target + "." + source)
            edges[prefix + target, prefix + output] = {}
            edges[prefix + output, CENTER + "." + target] = {**choices[loc], **transmit[loc]}
        options.append(choices)
    check("route choices", len(edges), 80)
    table = memory_positions(read, grid[CENTER]["bits"]["BLOCK_RAM"])
    report["mapping"] = dict(rows=1024, lanes=18, bits=BITS, distinct_offsets=BITS,
                             repeating_rows=8, stride_bits=3219,
                             first=table[0], last=table[-1], mode_bits=len(mode))
    return Reader(table, ports, mode, edges, options, transmit)


def bindings(sources):
    pins = PINS["pins"].copy()
    for i, choice in enumerate(sources):
        pins[f"addr[{i}]"] = choice + f".BRAM_IMUX_ADDRARDADDRU{i+5}"
    return pins


def writes(fields):
    return sorted(2 * position(*at) + value for at, value in fields.items())


class Reader:
    def __init__(self, table, ports, mode, edges, choices, transmit):
        self.table, self.ports, self.mode = table, ports, mode
        self.edges, self.choices, self.transmit = edges, choices, transmit

    def verify(self, package):
        bins = package["bindings"]
        wires = bins["wires"]
        for site in package["device"]["sites"]:
            actual = {k: wires[index] for k, index in site["pins"].items()}
            if site["kind"] == KIND:
                check("RAM site", site["name"], "RAMB18_X0Y3")
                check("port A", actual, self.ports)
                check("mode", sorted(site["writes"]), writes(self.mode))
                check("INIT length", len(site["params"]), BITS)
                for i, (entry,) in enumerate(site["params"]):
                    check(f"logical bit {i}", entry, 2 * position(*self.table[i//18][i%18]) + 1)
            elif site["kind"] == "truth:1":
                check("EN boundary", actual, {"O": self.ports["EN"]})
            else:
                check("tap", list(actual.values()), [site["pad"]])
        graph = package["graph"]
        seen = set()
        for wire, arcs in zip(wires, graph["edges"], strict=True):
            for arc in arcs:
                edge = wire, wires[arc["to"]]
                check("orientation", (edge in seen, arc["invert"]), (False, False))
                s = arc["start"]
                check(str(edge), sorted(graph["writes"][s:s + arc["count"]]), writes(self.edges[edge]))
                seen.add(edge)
        check("switch count", len(seen), len(self.edges))

    def decode(self, image, pins):
        data = decode_bytes(image)
        for pos, value in self.mode.items():
            check("mode", pos in data, bool(value))
        sources = []
        for i, group in enumerate(self.choices):
            active = [loc for loc, setting in group.items()
                      if all((p in data) == v for p, v in setting.items())]
            check("address driver", len(active), 1)
            src = active[0]
            start = src + f".BRAM_IMUX_ADDRARDADDRU{i+5}"
            check("origin", start, pins[f"addr[{i}]"])
            sources.append(src)
        for tile, enable in self.transmit.items():
            pos, = enable
            check("shared activation", pos in data, tile in sources)
        for name, wire in pins.items():
            if name.startswith("addr["):
                continue
            side, _, lane = name.rstrip("]").partition("[")
            role = {"clk": "CLK", "we": "WE", "data": "D", "value": "Q"}[side]
            check(name + " tap", wire, self.ports[role + lane])
        # Bits in other tiles or unrelated source selectors cannot disappear
        # just because the selected route and number of active blocks match.
        expected = {key for key, val in self.mode.items() if val}
        for i, src in enumerate(sources):
            expected.update(k for k, v in self.choices[i][src].items() if v)
            expected.update(k for k, v in self.transmit.get(src, {}).items() if v)
        check("control population", {key for key in data if key[0] < RAM} == expected, True)
        rows = [sum((at in data) << i for i, at in enumerate(row)) for row in self.table]
        check("payload population", sum(x.bit_count() for x in rows), len(data) - len(expected))
        return rows, sources


def contents(rows):
    return "".join(f"{word:05x}\n" for word in rows)


def transactions(rows):
    # Independent expected results for all initial rows and two writes. A
    # changed input while the clock stays high is not another transaction.
    for address, word in enumerate(rows):
        yield 0, address, 0, word
    yield 1, 0, 0x15555, rows[-1]
    yield 0, 0, 0, 0x15555
    yield 1, 1023, 0x2AAAA, 0x15555
    yield 0, 1023, 0, 0x2AAAA
    yield 0, 8, 0, rows[8]


def events(rows):
    last = None
    for we, addr, data, answer in transactions(rows):
        # Leave the physical output unconstrained until the first read.
        yield dict(clk=0, we=we, addr=addr, data=data), last
        yield dict(clk=1, we=we, addr=addr, data=data), answer
        last = answer
        if we:
            yield dict(clk=1, we=1, addr=8, data=0x3FFFF), last


def simulate(kit, name, rows):
    vectors = []
    for inputs, value in events(rows):
        vector = {"inputs": inputs}
        if value is not None:
            vector.update(expect=dict(value=value))
        vectors.append(json.dumps(vector))
    output = kit.invoke(kit.out / ("sim-" + name), {TOP: (HERE / TOP).read_bytes(),
                        "rows.hex": contents(rows), "events.jsonl": "\n".join(vectors) + "\n"},
                        [TOP, "--image", "DATA=rows.hex", "--events", "events.jsonl"])
    trace = list(map(json.loads, output.splitlines()))
    end = trace.pop()
    check("source observations", (end["events"], end["checked"]), (2060, 2059))
    return dict(summary=end, last_events=trace[-12:])


def replay(initial, expected):
    array = initial.copy()
    previous = 0
    output = None
    writes = []
    for i, (inputs, value) in enumerate(events(expected)):
        if inputs["clk"] > previous:
            address = inputs["addr"]
            if inputs["we"]:
                array[address] = inputs["data"]
                writes.append([address, array[address]])
            else:
                output = array[address]
        if value is not None:
            check(f"event {i+1}", output, value)
        previous = inputs["clk"]
    check("write edges", writes, [[0, 0x15555], [1023, 0x2AAAA]])
    return dict(events=i+1, writes=writes, last=output)


def produce(kit, label, pack, pins, rows, seed, *opts, source=None, reject=None):
    dest = kit.out / label
    if source is None:
        source = (HERE / TOP).read_text()
    binding = json.dumps(dict(PINS, pins=pins))
    inputs = {**pack, TOP: source, "pins.json": binding}
    args = ["implement", TOP, "--pins", "pins.json", "--device-data", "data",
            "--seed", str(seed), "--out", "out", *opts]
    if rows is not None:
        inputs["rows.hex"] = contents(rows)
        args.extend(["--image", "DATA=rows.hex"])
    result = kit.invoke(dest, inputs, args, reject=[reject] if reject else [])
    if reject:
        return result
    files = {p.name: p.read_bytes() for p in (dest / "work/out").iterdir()}
    check_bundle(json.loads(result), files, binding)
    return files


def reconcile(files, seed, rows, sources):
    report = json.loads(files["report.json"])
    check("cells", report["resources"], {"input": 29, "clock": 1, "output": 18, "truth:1": 1, KIND: 1})
    check("seed", report["seed"], seed)
    check("timing", report["timing"], "not_verified")
    layout = json.loads(files["layout.json"])
    circuit = json.loads(files["circuit.json"])["cells"]
    (ram_id, cell), = [(i, c) for i, c in enumerate(circuit) if c["kind"] == KIND]
    bindings = report["device_bindings"]
    check("site", bindings["sites"][layout["sites"][ram_id]]["name"], "RAMB18_X0Y3")
    check("cell parameters", cell["params"] == [(w >> i) & 1 for w in rows for i in range(18)], True)
    edges = {(e["from"], e["index"]): e for e in bindings["switches"]}
    wires = bindings["wires"]
    for i, src in enumerate(sources):
        hops = layout["routes"][str(cell["inputs"][f"A{i}"])]
        active = [edges[tuple(h)] for h in hops]
        check(f"A{i} switch count", len(active), 2 if src == CENTER else 4)
        check(f"A{i} upstream", any(wires[e["from"]] == src + f".BRAM_IMUX_ADDRARDADDRU{i+5}"
                                    for e in active), True)
    switches = sum(2 if src == CENTER else 4 for src in sources)
    check("all switches", (report["switches"], report["unknown_switch_delays"]), (switches, switches))


def compare_rows(reader, image, pins, expected):
    rows, sources = reader.decode(image, pins)
    for i, (word, want) in enumerate(zip(rows, expected, strict=True)):
        check(f"row {i}", word, want)
    return rows, sources


def faults(reader, audit, report, full, mixed):
    local = bindings(CHOICES["local"])
    pins = bindings(CHOICES["mixed"])
    ones = [0x3FFFF] * 1024
    lost = bytearray(full)
    start = 157 * WORDS.size
    lost[start:start+WORDS.size] = bytes(WORDS.size)
    audit.reject("row 1016", 0, compare_rows, reader, lost, local, ones)
    for lane in (16, 17):
        damaged = toggle(full, reader.table[1023][lane])
        audit.reject("row 1023", 0x3FFFF ^ (1 << lane), compare_rows, reader, damaged, local, ones)
    audit.reject("length", 64236, reader.decode, full[:28*404] + full[29*404:], local)
    audit.reject("padding", True, reader.decode, full[:-1] + b"\x01", local)
    stale = toggle(full, reader.table[1023][16], repair=False)
    word = WORDS.unpack_from(stale, start)[50] & 8191
    audit.reject("ECC 00c0007f", word, reader.decode, stale, local)

    choices = reader.choices[0]
    change = [p for p, value in choices[LOWER].items() if choices[UPPER][p] != value]
    audit.reject("origin", UPPER + ".BRAM_IMUX_ADDRARDADDRU5", reader.decode, toggle(mixed, *change), pins)
    report["corrected_ecc"] = []
    for name, bits in (("mode", reader.mode),
                       ("address driver", {p: 1 for group in reader.choices for p in group[CENTER]}),
                       ("shared activation", {p: 1 for item in reader.transmit.values() for p in item})):
        for pos in bits:
            bad = toggle(mixed, pos)
            actual = 0 if name == "address driver" else not bits[pos]
            audit.reject(name, actual, reader.decode, bad, pins)
            report["corrected_ecc"].append(dict(at=pos, first_error=name))
    check("broken control coverage", len(report["corrected_ecc"]), 48)


def exercise(exe, out, report):
    out.mkdir()
    kit = Kit(exe, out, "interpreter")
    audit = Audit()
    report.update(inputs=audit.inputs, rejected=audit.rejections, full_image="not_run", board="not_run")
    reader = reference(audit, report)
    sparse = [0] * 1024
    for row, lane in ((0, 0), (0, 8), (7, 9), (8, 17), (1016, 0), (1023, 16), (1023, 17)):
        sparse[row] |= 1 << lane
    check("sparse input", [int(v, 16) for v in (HERE / "sparse.hex").read_text().splitlines()], sparse)
    check("default pins", PINS["pins"], bindings(CHOICES["upper"]))
    examples = {"sparse": sparse, "edited": sparse[:-1] + [1 << 16]}
    report["simulation"] = {name: simulate(kit, name, rows) for name, rows in examples.items()}
    direct = {SOURCE: (HERE / "device.toml").read_text()}
    receipt = json.loads(kit.invoke(out / "pack", direct, ["device", "compile", "data", "--out", "out"]))
    report["compile"] = receipt
    check("package", [receipt[k] for k in ("wires", "sites", "switches", "bits")],
          [129, 70, 80, 502164])
    packed = {PACK: (out / "pack/work/out/device.pir.json").read_bytes()}
    reader.verify(json.loads(packed[PACK]))
    runs = report["deliveries"] = []

    def deliver(label, pins, rows, seed):
        for stage, package in (("direct", direct), ("compiled", packed)):
            files = produce(kit, label + "-" + stage, package, pins, rows, seed)
            image = files["image.bit"]
            words, sources = compare_rows(reader, image, pins, rows)
            observed = replay(words, rows)
            reconcile(files, seed, words, sources)
            if stage == "direct":
                first = files
            else:
                for key in ("layout.json", "circuit.json", "image.bit"):
                    check(key, files[key] == first[key], True)
        runs.append(dict(label=label, seed=seed, sources=sources, ones=sum(x.bit_count() for x in words),
                         tail=words[-8:], replay=observed))
        return image, words

    images = {}
    for name, sources in CHOICES.items():
        for seed in (1, 7, 41):
            for version, rows in examples.items():
                image, _ = deliver(f"{name}-{seed}-{version}", bindings(sources), rows, seed)
                check("seed stability", image == images.setdefault((name, version), image), True)
                check("same data", image[30*404:] == images["local", version][30*404:], True)
            check("one DIP bit", sorted(decode_bytes(images[name, "sparse"]) ^
                                       decode_bytes(images[name, "edited"])), [(RAM + 127, 17, 31)])
    check("distinct address and word combinations", len(set(images.values())), 8)
    pins = bindings(CHOICES["local"])
    deliver("zero", pins, [0] * 1024, 1)
    full, words = deliver("full", pins, [0x3FFFF] * 1024, 1)
    check("last 128 DI", sum((w & 0x1FEFF).bit_count() for w in words[-8:]), 128)
    check("last 128 DIP", sum((w & 0x20100).bit_count() for w in words[-64:]), 128)
    labels = [0] * BITS
    for k in range(15):
        rows = [sum((((row * 18 + i + 1) >> k) & 1) << i for i in range(18)) for row in range(1024)]
        _, decoded = deliver(f"label-{k}", pins, rows, 1)
        for row, word in enumerate(decoded):
            for i in range(18):
                labels[row*18+i] |= ((word >> i) & 1) << k
    check("position labels", labels == list(range(1, BITS+1)), True)
    report["labels"] = len(labels)
    faults(reader, audit, report, full, images["mixed", "sparse"])

    rejected = report["producer_errors"] = {}
    source = (HERE / TOP).read_text()
    bad = direct[SOURCE].replace("    176, 192, 208,", "    192, 208,")
    rejected["short"] = produce(kit, "short", {SOURCE: bad}, pins, sparse, 1,
                                reject="expected 18432 offsets")
    rejected["missing"] = produce(kit, "missing", direct, pins, None, 1,
                                  source=source.replace(" init DATA", ""), reject="uninitialized bits")
    rejected["collision"] = produce(kit, "collision", packed, pins, sparse, 1,
                                    source=source.replace("addr, !we", "addr, we"),
                                    reject="cannot prove exclusive read/write")
    wrong = pins.copy()
    wrong["addr[0]"], wrong["addr[9]"] = pins["addr[9]"], pins["addr[0]"]
    rejected["crossed"] = produce(kit, "crossed", direct, wrong, sparse, 1,
                                  reject="no feasible placement and routing")
    rejected["timing"] = produce(kit, "timing", packed, pins, sparse, 1, "--opt", "timing-3",
                                 reject="no early/late timing scenarios")
    original, _ = deliver("restored", PINS["pins"], sparse, 1)
    check("rollback", original == images["upper", "sparse"], True)
    report["status"] = "pass"
