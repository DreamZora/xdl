"""Recover static CMUXCR source choices and RCLK-to-TCLK routes without guessing driver polarity."""
import argparse
from itertools import product
import json
from pathlib import Path
import re
import struct
import subprocess
import tomllib

from experiments.stage196.harness import Kit, PACK, SOURCE, emit
from experiments.through197.kits.models import check_bundle
from . import cv_bank as raw, cv_logic_link as link, cv_transport as cram
from .common import Audit, check

HERE = Path(__file__).with_name("cv-periphery")
TOP = "periphery.xum"
WORDS = 227
HEIGHT = 9669
PAGES = 43
SPAN = PAGES * 916
SIZE = SPAN + cram.COLUMNS * cram.STRIDE
OFFSET = 53539200
BALLS = ("V11", "Y13")
GPIO = ("GPIO.032.000.0:COMBOUT", "GPIO.056.000.0:COMBOUT")
PORTS = (2, 5)
TAPS = tuple(f"CMUXCR.005.000:SELECT.{i}" for i in PORTS)
BINDING = json.loads((HERE / "pins.json").read_bytes())
SOURCES = {TOP: (HERE / TOP).read_bytes(), link.TOP: (link.HERE / link.TOP).read_bytes()}


def bit(i, plane=0):
    # The longest plane, not the length of this plane, defines word zero.
    return OFFSET + (HEIGHT - 1 - i) * 32 + plane


def wire_byte(i):
    page, word = divmod(HEIGHT - 1 - i, WORDS)
    return 916 * page + 4 + 4 * word


def reference(audit):
    def read(name):
        return audit.read("mistral", name)

    die = read("libmistral/cvd-sx120f.cc")
    lengths = list(map(int, re.findall(r"\d+", die.split("// pram sizes")[1].split("}")[0])))
    check("PRAM geometry", (len(lengths), lengths.index(max(lengths)), max(lengths)), (15, 2, HEIGHT))
    check("page count", (HEIGHT + WORDS - 1) // WORDS, PAGES)
    check("last unused words", PAGES * WORDS - HEIGHT, 92)
    check("corner address", read("data/sx120f-pram.txt").splitlines()[0].split(),
          ["00.00000-00111", "cmuxc", "005.000"])
    pkg = read("data/sx120f-pkg.txt").split("\nu23 ")[1].split("\nf31 ")[0]
    pins = {row[2]: row[3:] for row in map(str.split, pkg.splitlines()[1:])}
    p2p = read("data/sx120f-p2p.txt").splitlines()
    cmux = read("data/sx120f-cmux.txt").split("\nCMUX 005.000\n")[1].split("\nCMUX ")[0]
    corner = {name: row for name, *row in map(str.split, cmux.splitlines())}
    for index, (ball, src, bank) in enumerate(zip(BALLS, GPIO, ("3B", "4A"), strict=True)):
        coord = src.split(":")[0].removeprefix("GPIO.")
        check(ball, pins[ball][:2], ["gpio:" + coord, "ioblock:" + bank])
        check(ball + " corner", corner["clkpin"][2 * index], src)
        check(ball + " connection", p2p.count(f"{src} CMUXCR.005.000:CLKPIN.{2 * index}"), 1)
    p2r = read("data/sx120f-p2r.txt").splitlines()
    check("clock block", p2r[0], "CMUXCR 005 000")
    check("regional outputs", p2r[2].split(), ["clkout", "6", ".", *corner["rclk"][:6]])
    check("selected outputs", tuple(corner["rclk"][j] for j in PORTS), link.REFS)
    polarity = read("docs/gendoc/cmuxcr-dp2r.rst")
    check("undetermined CLKOUT phase", bool(re.search(r"CLKOUT.*RCLK\s*\|\s*\?", polarity)), True)
    muxes = read("docs/gendoc/cmuxcr-links.rst")
    for code, select in (("08", "CLKPIN_SEL.0"), ("0f", "DEFAULT.0")):
        record, = [s for s in muxes.splitlines() if f" {code} " in s]
        check(code, [col.strip() for col in record.split("|")[2:-1]], [select] * 6)

    table = read("data/cmuxc-mux.txt").splitlines()

    def field(name):
        i, = [i for i, line in enumerate(table) if line.startswith("r " + name + " ")]
        return i, table[i].split(maxsplit=3)

    def coords(name):
        _, row = field(name)
        return [list(map(int, group.split())) for group in row[3].split("|")]

    select = coords("clkpin_sel_0")
    enable = coords("enable_register_mode")
    power = coords("enable_register_power_up")
    i, row = field("input_sel")
    check("input format", row[-1], "r+:4")
    inputs = [list(map(int, line.split()[1:])) for line in table[i+1:i+7]]
    iclk_row, = [i for i, line in enumerate(table) if line.startswith("Y iclk_sel ")]
    check("ICLK format", table[iclk_row].split()[2], "r+:5")
    iclk = [int(n) for line in table[iclk_row+1:iclk_row+5] for n in line.split()[1:]]
    check("ICLK idle", iclk, list(range(84, 104)))
    for key, rows in (("clkpin_sel_0", ["0 0 !", "1 2"]),
                      ("enable_register_mode", ["0 enout", "1 reg1_enout", "2 reg2_enout", "3 vcc !"]),
                      ("enable_register_power_up", ["0 1 !", "1 0"])):
        i, _ = field(key)
        check(key, [s.strip() for s in table[i+1:i+1+len(rows)]], rows)
    fields = [select[i] + inputs[i] + enable[i] + power[i] for i in range(6)]
    check("output 2", fields[2], [20, 37, 31, 29, 44, 9, 17, 79])
    check("output 5", fields[5], [56, 35, 27, 24, 47, 19, 18, 83])
    check("location", [wire_byte(fields[j][0]) for j in PORTS], [38932, 38788])
    idle = set(iclk) | {p for row in fields for p in row[1:7]}
    check("idle positions", len(idle), 56)
    return lengths, fields, idle


def check_pack(package, baseline, fields, idle):
    device = package["device"]
    check("defaults", sorted(device["ones"]), sorted(baseline["device"]["ones"] + [bit(i) for i in idle]))
    pram, core = device["recipe"]["frames"]
    check("CRAM packet", [core] == baseline["device"]["recipe"]["frames"], True)
    records = [dict(address=n, region=0, source=OFFSET + 32 * WORDS * n) for n in range(PAGES)]
    check("PRAM pages", pram["bank"]["records"], records)
    # Keep the physical identities of the prior core independent of local wire IDs.
    def core_bindings(pack, name, offset):
        values = pack["bindings"][name][offset:]
        if name in ("sites", "switches"):
            values = [{k: v for k, v in row.items() if k != "line"} for row in values]
        if name == "switches":
            for row in values:
                row["from"] -= offset
                row["to"] -= offset
        return values

    for name in ("wires", "resources", "sites", "switches"):
        check("same " + name, core_bindings(package, name, 4) == core_bindings(baseline, name, 0), True)
    graph = package["graph"]
    wires = package["bindings"]["wires"]
    check("corner wires", wires[:4], [*GPIO, *TAPS])
    for source, row in enumerate(graph["edges"][:2]):
        check("two taps", [edge["to"] for edge in row], [2, 3])
        for edge, j in zip(row, PORTS, strict=True):
            check("premux", edge["invert"], False)
            writes = graph["writes"][edge["start"]:edge["start"]+edge["count"]]
            values = [source, 0, 0, 0, 1, 1, 1, 0]
            check(f"output {j} field", writes, [bit(i)*2 + v for i, v in zip(fields[j], values, strict=True)])
    check("no path across unknown phase", graph["edges"][2:4], [[], []])


def pages(image):
    check("length", len(image), SIZE)
    words = []
    for j in range(PAGES):
        block = image[j*916:(j+1)*916]
        check(f"header {j}", block[:4].hex(), "2ac50100" if j == 42 else "00000000")
        check(f"gap {j}", block[912:914].hex(), "0000")
        check(f"CRC16 {j}", block[914:].hex(), cram.modbus(block[:914]).hex())
        words.extend(struct.unpack_from("<227I", block, 4))
    check("trailing words", words[HEIGHT:], [0] * 92)
    return words[HEIGHT-1::-1]


def selected(words, fields, idle, wanted):
    # Validate the whole page set, not just the asserted bits of the active fields.
    enabled = {index for index, word in enumerate(words) if word & 1}
    check("outside plane zero", any(word >> 1 for word in words), False)
    for j, row in enumerate(fields):
        code = sum(int(i in enabled) << n for n, i in enumerate(row))
        check(f"main {j}", (code >> 1) & 15, 8 if j in wanted else 15)
        check(f"enable {j}", (code >> 5) & 3, 3)
        check(f"power {j}", code >> 7, 0)
        check(f"source {j}", code & 1, wanted.get(j, 0))
    auxiliary = set(range(84, 104))
    check("other CMUXCR fields", sorted(enabled - {i for row in fields for i in row}), sorted(auxiliary))
    if not wanted:
        check("idle page", sorted(enabled), sorted(idle))
    return {ref: GPIO[words[fields[j][0]] & 1] for j, ref in zip(PORTS, link.REFS) if j in wanted}


def inspect(kit, data, name, image, values, error=None):
    flags = [arg for p in values for arg in ("--bit", str(p))]
    answer = kit.command(kit.out / ("inspect-" + name), {**data, "image.bit": image},
                         "device", "inspect", "data", "--image", "image.bit", *flags,
                         reject=["E_DEVICE_INSPECT", error] if error else [])
    if error:
        return answer
    check("wire format", answer["image"], dict(bytes=SIZE, packets=2, skipped=0, trimmed_bytes=0))
    for (p, value), row in zip(values.items(), answer["matches"], strict=True):
        check("native readback", (row["bit"], row["value"], row["sent"]), (p, bool(value), True))
    return values


def core_oracle(root, revision):
    # This job already has the pinned Mistral graph and the independently
    # verified driver table. Reuse those inputs rather than the producer map.
    source = json.loads((root / "cv-window.json").read_bytes())
    links = source["h3_projection"]
    check("pin and driver oracle", (source["revision"], links["status"]), (revision, "pass"))
    selectors = links["selectors"]
    for group in selectors.values():
        group["codes"] = {int(code): wire for code, wire in group["codes"].items()}
    mapping = {raw.bit(*p): s["offset"] + n for s in selectors.values() for n, p in enumerate(s["positions"])}
    check("core selectors", len(mapping), 138)
    arcs = {(row["src"], row["dst"]): row for row in links["links"]}
    return mapping, link.Reader(selectors, links["fixed"], arcs)


def screen(kit, data, name, pins, shared=False, reject=(), extra=(), blocked=None):
    board = dict(BINDING, pins=pins)
    if blocked:
        board["disabled_switches"] = blocked
    inputs = {**data, **SOURCES, "pins.json": json.dumps(board)}
    where = kit.out / name
    response = kit.command(where, inputs, "implement", TOP, "--lib", link.TOP, "--pins", "pins.json",
                           "--seed", "1", "--device-data", "data", "-P", "SHARED=" + str(shared).lower(),
                           "--out", "out", *extra, reject=reject)
    if reject:
        return response
    products = {p.name: p.read_bytes() for p in (where / "work/out").iterdir()}
    check_bundle(response, products, inputs["pins.json"])
    check("physical paths", (response["switches"], response["unknown_switch_delays"]), (27, 27))
    check("timing", response["timing"], "not_verified")
    return products


def simulation(kit, shared):
    ports = ("primary", "alternate", "west", "east", "left_ref", "right_ref")
    vectors = []
    for row in product((0, 1), repeat=len(ports)):
        inputs = dict(zip(ports, row, strict=True))
        expected = {key: inputs[src] for key, src in link.ORIGINS.items()}
        expected.update(sel2=row[0], sel5=row[0 if shared else 1])
        vectors.append(json.dumps(dict(inputs=inputs, expect=expected)))
    mode = str(shared).lower()
    reply = kit.invoke(kit.out / ("sim-" + mode), {**SOURCES, "inputs.jsonl": "\n".join(vectors)+"\n"},
                       [TOP, "--lib", link.TOP, "-P", "SHARED=" + mode, "--sim", "inputs.jsonl"])
    summary = json.loads(reply.splitlines()[-1])
    check("boundary rows", summary["checked"], 64)
    return summary


def tags(kit, text, lengths, original):
    # Distinct offsets in every page, including the short final page.
    # Plane 2 is the longest and includes the very first and last data words.
    positions = {(2, HEIGHT - 1 - (j * WORDS + j + 1)) for j in range(PAGES)}
    for plane, count in enumerate(lengths):
        positions.add((plane, 112 if plane == 0 else 0))
        positions.add((plane, count - 1))
    check("tag count", len(positions), PAGES + 2*len(lengths))
    markers = [bit(index, plane) for plane, index in sorted(positions)]
    initial = tomllib.loads(text)["ones"]
    tagged = re.sub(r"^ones = \[.*?^\]", "ones = " + json.dumps(initial + markers), text, flags=re.M | re.S)
    outputs = screen(kit, {SOURCE: tagged}, "tags", BINDING["pins"])
    image = outputs["image.bit"]
    words = pages(image)
    for plane, index in positions:
        check(f"plane {plane} index {index}", words[index] >> plane & 1, 1)
        words[index] ^= 1 << plane
    check("untagged pages", words == pages(original), True)
    check("same core", image[SPAN:] == original[SPAN:], True)
    return dict(markers=len(markers), planes=len(lengths), pages=PAGES)


def faults(kit, audit, data, image, fields, idle, opposite, mapping, reader):
    def flip(pos, repair=True):
        out = bytearray(image)
        out[pos] ^= 1
        if repair:
            page = 916 * (pos // 916)
            out[page+914:page+916] = cram.modbus(bytes(out[page:page+914]))
        return bytes(out)

    failures = {}
    for error, pos in (("header", 42 * 916), ("gap", 42 * 916 + 912), ("CRC16", 42 * 916 + 914)):
        bad = flip(pos, error != "CRC16")
        size = 4 if error == "header" else 2
        audit.reject(error + " 42", bad[pos:pos+size].hex(), pages, bad)
        failures[error] = inspect(kit, data, error, bad, {bit(20): 0}, "invalid check field at byte")
    short = image[916:]
    audit.reject("length", SIZE - 916, pages, short)
    failures["missing_page"] = inspect(kit, data, "missing", short, {bit(20): 0}, "invalid or truncated frame")

    # The page checksums remain valid. Xumi must recover the altered bit;
    # the independent hardware oracle must locate the *semantic* difference.
    for field, address, code in (("source", 20, 1), ("main", 37, 9), ("enable", 9, 2), ("power", 79, 1)):
        bad = flip(wire_byte(address))
        audit.reject(field + " 2", code, selected, pages(bad), fields, idle, {2: 0, 5: 1})
        failures[field] = inspect(kit, data, field, bad, {bit(address): address != 9})
    # All HCLK codes and checksums are legal, but the left tap is now
    # driven by the opposite RCLK. Do not infer equivalence from counts.
    audit.reject("left_tick origin", link.REFS[1], reader.decode, raw.extract(opposite, mapping, 19), link.PINS)
    failures["restored"] = inspect(kit, data, "restore", image,
                                   {bit(20): 0, bit(56): 1, raw.bit(1473, 1156): 1, raw.bit(1474, 1070): 1})
    return failures


def exercise(kit, audit, report):
    prior = kit.out.parent / "cv-transport"
    previous = json.loads((prior / "report.json").read_bytes())
    check("column control", (previous["status"], previous["revision"]), ("pass", report["revision"]))
    mapping, reader = core_oracle(prior.parent, report["revision"])
    _, suppressed = cram.zones(audit)
    lengths, fields, idle = reference(audit)
    check("original pins", BINDING, dict(part=raw.PART, package="internal-no-pads", pins=dict(
        link.PINS, primary=GPIO[0], alternate=GPIO[1], sel2=TAPS[0], sel5=TAPS[1])))
    report["simulation"] = {str(s).lower(): simulation(kit, s) for s in (False, True)}
    text = (HERE / "device.toml").read_text()
    receipt = report["compile"] = kit.command(kit.out / "pack", {SOURCE: text},
                                              "device", "compile", "data", "--out", "out")
    data = {PACK: (kit.out / "pack/work/out/device.pir.json").read_bytes()}
    check_pack(json.loads(data[PACK]), json.loads((prior / "pack/work/out/device.pir.json").read_bytes()),
               fields, idle)
    report.update(planes=lengths, pages=PAGES, stride=916, bytes=SIZE,
                  phase="unknown_at_clkout", timing="not_verified", rbf="not_run", board="not_run")
    runs = report["deliveries"] = []
    base = BINDING["pins"]
    exchanged = dict(base, primary=GPIO[1], alternate=GPIO[0])
    horizontal = dict(base, left_ref=link.REFS[1], right_ref=link.REFS[0])

    def submit(name, pins, shared=False, control="base-crossing"):
        files = screen(kit, data, name, pins, shared)
        image = files["image.bit"]
        words = pages(image)
        wanted = {2: GPIO.index(pins["primary"]), 5: GPIO.index(pins["primary" if shared else "alternate"])}
        sources = selected(words, fields, idle, wanted)
        core = cram.unpack(image[SPAN:], suppressed)
        compact = raw.extract(core, mapping, 19)
        paths = reader.decode(compact, pins)
        check("first sector", compact[0] & 31, 2)
        check("second sector", int.from_bytes(compact[:2], "little") >> 5 & 31, 4)
        check("identical CRAM", image[SPAN:] == (prior / control / "work/out/image.bit").read_bytes(), True)
        by_ball = {r: BALLS[GPIO.index(src)] for r, src in sources.items()}
        selected_balls = [by_ball[paths[key][0]] for key in link.CLOCKS]
        ordered = [wanted[j] for j in PORTS]
        if pins["left_ref"] != link.REFS[0]:
            ordered.reverse()
        check("three source identities", selected_balls, [BALLS[k] for k in (*ordered, ordered[1])])
        for j, rclk, tap in zip(PORTS, link.REFS, TAPS, strict=True):
            paths[f"sel{j}"] = [sources[rclk], tap]
        link.reconcile(files, paths)
        response = json.loads(files["report.json"])
        check("same compiled data", response["data_sha256"], receipt["data_sha256"])
        runs.append(dict(name=name, sources=by_ball, tclk_origins=selected_balls,
                         selectors=compact.hex(), paths=paths, reference=control,
                         page42_crc=image[SPAN-2:SPAN].hex()))
        return files, core

    original, _ = submit("base", base)
    image = original["image.bit"]
    for name, pins, shared, changes in (("swap", exchanged, False, [20, 56]),
                                      ("shared-v11", base, True, [56]), ("shared-y13", exchanged, True, [20])):
        files, _ = submit(name, pins, shared)
        new = files["image.bit"]
        delta = [i for i in range(SPAN-2) if image[i] != new[i]]
        check("changed PRAM byte positions", delta, sorted(map(wire_byte, changes)))
        check("changed only plane zero", all(image[i] ^ new[i] == 1 for i in delta), True)
        check("new page check", image[SPAN-2:SPAN] != new[SPAN-2:SPAN], True)
        runs[-1]["changes"] = delta
        if name == "shared-v11":
            runs[-1]["inspected"] = inspect(kit, data, name, new, {bit(20): 0, bit(56): 0})
    swapped, other = submit("horizontal", horizontal, control="swap-crossing")
    alternate, _ = submit("data", dict(base, west=link.SEND[0][1]), control="source-crossing")
    for files in (swapped, alternate):
        check("unchanged PRAM", files["image.bit"][:SPAN] == image[:SPAN], True)
    idle_files, _ = cram.deliver(kit, data, "base-pair", "idle")
    unselected = idle_files["image.bit"]
    selected(pages(unselected), fields, idle, {})
    cram.unpack(unselected[SPAN:], suppressed)
    check("idle reference", unselected[SPAN:] == (prior / "base-pair/work/out/image.bit").read_bytes(), True)
    report["idle_input_codes"] = [15] * 6
    report["boundaries"] = tags(kit, text, lengths, image)
    report["faults"] = faults(kit, audit, data, image, fields, idle, other, mapping, reader)
    report["closed"] = screen(kit, data, "closed", base, blocked=["clkpin0_to_sel2"],
                              reject=["E_IMPLEMENT", "no verified implementation"])
    report["ball"] = screen(kit, data, "ball", dict(base, primary="V11"), reject=["E_IMPLEMENT", "V11"])
    report["timing_rejection"] = screen(kit, data, "timing", base, extra=("--opt", "timing-3"),
                                        reject=["E_IMPLEMENT", "no early/late timing scenarios"])
    restored, _ = submit("restore", base)
    for item in ("image.bit", "layout.json", "circuit.json"):
        check("restored " + item, restored[item] == original[item], True)
    report.update(status="pass", restored=True)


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
