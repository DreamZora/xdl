"""Read GPIO regions and their six CMUXCR consumers independently of Xumi placement."""
import argparse
from itertools import product
import json
from pathlib import Path
import re
import subprocess
import tomllib

from experiments.evidence_output import save_report
from experiments.stage196.harness import Kit, PACK, SOURCE, emit
from experiments.through197.kits.models import check_bundle
from . import cv_bank as raw, cv_logic_link as link, cv_options as wire, cv_periphery as pins
from . import cv_select, cv_transport as cram, cyclone
from .common import Audit, REVISIONS, check

HERE = Path(__file__).with_name("cv-gpio")
FAN = json.loads((HERE / "fanout.json").read_bytes())
DUAL = json.loads((HERE / "dual.json").read_bytes())
TARGET = "CMUXCR.005.000"
TAPS = tuple(f"{TARGET}:SELECT.{n}" for n in range(6))
SOURCES = ("V11", "V12", "Y13", "Y15", "W11", "W12", "AA13", "AA15")
VARIANTS = {"089.043", "089.066"}


def tables(path):
    """Read the per-lane field definitions, including the two drive variants."""
    fields = {}
    for line in path.read_text().splitlines():
        if line.startswith("  *"):
            rows.append(list(map(int, line.split()[1:])))
        elif line and not line.startswith(" "):
            kind, name, spec, *positions = line.split()
            rows = [list(map(int, row.split())) for row in " ".join(positions).split("|")] if positions else []
            fields[kind, name] = rows
    return fields


def gpio(src, report):
    # Do not use the human-readable default annotations or the compiled package.
    pkg = (src/"sx120f-pkg.txt").read_text().split("\nu23 ")[1].split("\nf31 ")[0]
    balls = {}
    for row in map(str.split, pkg.splitlines()[1:]):
        for token in row[3:]:
            if token.startswith("gpio:"):
                balls[token[5:]] = (row[2], "hps" in row)
    slots = {row[1]: "serdes" in row for row in map(str.split, (src/"sx120f-iob.txt").read_text().splitlines())
             if row[2] == "gpio"}
    bonded = slots.keys() & balls.keys()
    check("U23 slot census", (len(balls), len(slots), len(bonded), sum(balls[k][1] for k in bonded)),
          (349, 472, 315, 170))
    fields = tables(src/"gpio-mux.txt")
    groups = {}
    variants = set()
    for line in (src/"sx120f-pram.txt").read_text().splitlines():
        data = line.split()
        if data[1] != "gpio":
            continue
        plane, start, end = map(int, re.split(r"[.-]", data[0]))
        check("GPIO stride", end+1-start, 191)
        groups[data[2]] = (plane, start)
        if data[3:] == ["-", "1"]:
            variants.add(data[2])
    check("GPIO variants", variants, VARIANTS)
    check("regions", len(groups), 118)
    defined = set()
    region = set()
    ones = set()
    pull = {}
    ground = []
    for block, (plane, base) in groups.items():
        lanes = [block+"."+str(i) for i in range(4)]
        special, = {slots[pin] for pin in lanes}
        offsets = set()
        for (kind, name), rows in fields.items():
            if (kind in ("x", "s") and not special) or (kind == "X" and special):
                continue
            for i, positions in enumerate(rows):
                check("alias "+name, offsets.isdisjoint(positions), True)
                offsets.update(positions)
                code = 0
                if name == "vod_level":
                    code = 1
                if kind in ("x", "X", "i"):
                    pin = lanes[i]
                    if name == "drive_strength" and pin not in bonded:
                        code = 255
                        ground.append((plane, base+positions[0]))
                    elif name == "iocsr_std":
                        code = int(block in variants)
                    elif name == "use_weak_pullup" and pin in bonded:
                        code = 1
                        pull[balls[pin][0]] = (plane, base+positions[0])
                ones.update((plane, base+p) for n, p in enumerate(positions) if code >> n & 1)
        check("declared rows", len(offsets), 163+special)
        check("field bounds", min(offsets) >= 0 and max(offsets) < 191, True)
        defined.update((plane, base+i) for i in offsets)
        region.update((plane, base+i) for i in range(191))
    check("GPIO geometry", (len(region), len(defined), len(ones), len(ground)), (22538, 19306, 1697, 157))
    check("weak pull taps", (pull["V11"], pull["Y13"]), ((1, 3879), (2, 1551)))
    report["gpio"] = dict(groups=len(groups), slots=len(slots), bonded=len(bonded), unbonded=len(ground),
                          hps_tagged=170, defined=len(defined), undefined=len(region-defined),
                          idle_ones=len(ones), low_variant=sorted(variants))
    return region, ones, pull, ground[0], balls


def corner(src, balls):
    group = (src/"sx120f-cmux.txt").read_text().split("\nCMUX 005.000\n")[1].split("\nCMUX ")[0]
    connections = {row[0]:row[1:5] for row in map(str.split, group.splitlines())}
    ports = connections["clkpin"] + connections["nclkpin"]
    coords = [p.split(":")[0].split(".", 1)[1] for p in ports]
    check("ball order", tuple(balls[coord][0] for coord in coords), SOURCES)
    check("clock contacts", [balls[coord][1] for coord in coords], [False]*8)
    p2p = (src/"sx120f-p2p.txt").read_text().splitlines()
    primary = (src.parent/"docs/gendoc/cmuxcr-links.rst").read_text().splitlines()
    p2r = (src/"sx120f-p2r.txt").read_text()
    inverted = {row[0]:tuple(map(int, row[1].split(".")))
                for row in map(str.split, (src/"sx120f-inv.txt").read_text().splitlines())
                if row and row[0].startswith("GOUT.")}
    controls = {}
    for idx, coord in enumerate(coords):
        x, y, lane = coord.split(".")
        kind = "CLKPIN" if idx < 4 else "NCLKPIN"
        check("pin to corner", p2p.count(f"{ports[idx]} {TARGET}:{kind}.{idx%4}"), 1)
        lines = p2r.split(f"\nGPIO {x} {y}\n")[1].split("\nGPIO ")[0].splitlines()
        row = next(line.split() for line in lines if line.startswith("  oein "))
        check("two OE terminals", row[2], "2")
        begin = 3+2*int(lane)
        controls[SOURCES[idx]] = [inverted[w] for w in row[begin:begin+2]]
    check("OEIN positions", len({p for pair in controls.values() for p in pair}), 16)
    mux = tables(src/"cmuxc-mux.txt")
    pre = []
    for code, name in enumerate(("CLKPIN_SEL.0", "CLKPIN_SEL.1", "NCLKPIN_SEL.0", "NCLKPIN_SEL.1"), 8):
        line, = [line for line in primary if f" {code:02x} " in line]
        check("source class", [s.strip() for s in line.split("|")[2:-1]], [name]*6)
        pre.append([i for (i,) in mux["r", name.lower().replace(".", "_")]])
    check("shared slot", (pre[1][3], pre[3][3]), (49, 49))
    return dict(zip(SOURCES, ports, strict=True)), controls, pre, mux["r", "input_sel"]


def asserted(words, region):
    return {(p, i) for p, i in region if words[i] >> p & 1}


def check_defaults(words, region, expected):
    actual = asserted(words, region)
    check("missing GPIO bits", len(expected-actual), 0)
    check("extra GPIO bits", len(actual-expected), 0)


def bit(data, pos):
    return data[pos // 8] >> (pos % 8) & 1


def polarity(data, oe):
    for ball, pair in oe.items():
        check("OEIN "+ball, [bit(data, raw.bit(*p)) for p in pair], [0, 1])


def selected(words, pre, main):
    result = {}
    for dst in range(6):
        code = sum((words[i] & 1) << n for n, i in enumerate(main[dst]))
        if code == 15:
            continue
        check("valid source code", 8 <= code < 12, True)
        slot = code-8
        channel = 4*(slot//2) + slot%2 + 2*(words[pre[slot][dst]] & 1)
        result[dst] = SOURCES[channel]
    return result


def require_path(words, pre, main, expected):
    observed = selected(words, pre, main)
    check("corner sources", observed, expected)
    return observed


def reference(codec, dest, expected):
    commands = [f"m {cyclone.PART}", "o COMPRESSION_DIS 1"]
    for ball in sorted(set(expected.values())):
        index = SOURCES.index(ball)
        x = (32, 40, 56, 64)[index%4]
        commands.append(f"s GPIO.{x:03d}.000:USE_WEAK_PULLUP.{index//4} 0")
    for tap, ball in expected.items():
        group, selector = divmod(SOURCES.index(ball), 4)
        name = "NCLKPIN" if group else "CLKPIN"
        commands.extend([f"s {TARGET}:INPUT_SEL.{tap} {8+2*group+selector%2:02x}",
                         f"s {TARGET}:{name}_SEL_{selector%2}.{tap} {selector}"])
    plan = dest/"control.bt"
    image = dest/"control.rbf"
    save_report(plan, "\n".join(commands)+"\n")
    subprocess.run([codec, "comp", plan, image], check=True, timeout=120)
    data = image.read_bytes()
    wire.read_options(data)
    return data


def check_pack(pack, ports, oe, pull, pre, main, defaults, fields):
    device = pack["device"]
    oracle = {pins.bit(i, p) for p, i in defaults} | {raw.bit(*pair[1]) for pair in oe.values()}
    prior = set(tomllib.loads((wire.HERE/"device.toml").read_text())["ones"])
    check("declared defaults", set(device["ones"]) == prior | oracle, True)
    sites = {s["name"]:s for s in device["sites"]}
    wires = pack["bindings"]["wires"]
    graph = pack["graph"]
    for ball, source in ports.items():
        p, index = pull[ball]
        a, b = [raw.bit(*xy) for xy in oe[ball]]
        check(ball+" input", sites[source]["pad"], ball)
        check(ball+" active", sites[source]["writes"], [2*pins.bit(index,p), 2*a, 2*b+1])
        edges = graph["edges"][wires.index(source)]
        check(ball+" destinations", {wires[e["to"]] for e in edges}, set(TAPS))
        for edge in edges:
            dst = TAPS.index(wires[edge["to"]])
            start = edge["start"]
            config = graph["writes"][start:start+edge["count"]]
            positions = {row[dst] for row in pre} | set(fields[dst])
            check(ball+" physical positions", sorted(x//2 for x in config), sorted(pins.bit(i) for i in positions))
            check("main selection", main[dst], fields[dst][1:5])
            check("non-inverting path", edge["invert"], False)


def produce(kit, name, data, design, board, *, reject=()):
    folder = kit.out/name
    binding = json.dumps(board)
    top = design+".xum"
    source = raw.SOURCES["pair"] if design == "pair" else HERE
    inputs = {**data, top:(source/top).read_bytes(), "pins.json":binding}
    receipt = kit.command(folder, inputs, "implement", top, "--device-data", "data",
                          "--pins", "pins.json", "--seed", "1", "--out", "out", reject=reject)
    if reject:
        return receipt
    files = {p.name:p.read_bytes() for p in (folder/"work/out").iterdir()}
    check_bundle(receipt, files, binding)
    check("timing", receipt["timing"], "not_verified")
    return files


def exercise_cases(kit, data, report):
    # All native outputs are created before the independent compiler is run.
    cases = {}
    for ball in SOURCES:
        board = dict(FAN, pins=dict(FAN["pins"], source_in=ball))
        cases[ball] = (produce(kit, ball, data, "fanout", board), dict.fromkeys(range(6), ball))
    for name, a, b in (("dual", "V11", "Y13"), ("swap", "Y13", "V11")):
        board = dict(DUAL, pins=dict(DUAL["pins"], a=a, b=b))
        cases[name] = (produce(kit, name, data, "dual", board), {2:a, 5:b})
    cases["idle"] = (produce(kit, "idle", data, "pair", dict(FAN, pins=raw.PAIR)), {})
    rejected = {}
    for name, board, err in (
        ("wrong-part", dict(FAN, part="5CSEBA4U23I7"), "part/package mismatch"),
        ("wrong-package", dict(FAN, package="F31"), "part/package mismatch"),
        ("cut", dict(FAN, disabled_switches=["V11_to_sel3"]), "E_IMPLEMENT"),
    ):
        failure = produce(kit, name, data, "fanout", board, reject=[err])
        rejected[name] = failure[:240]
    report["native_rejections"] = rejected
    restored = produce(kit, "restore", data, "fanout", FAN)
    for item in ("layout.json", "circuit.json", "image.bit"):
        check("restored "+item, restored[item] == cases["V11"][0][item], True)
    cases["restore"] = restored, cases["V11"][1]
    return cases


def page_flip(data, plane, index):
    changed = bytearray(data)
    addr = pins.wire_byte(index)
    changed[addr + plane//8] ^= 1 << (plane%8)
    start = addr//916 * 916
    changed[start+914:start+916] = cram.modbus(bytes(changed[start:start+914]))
    return bytes(changed)


def simulate(kit, name, files, recovered):
    board = json.loads(files["report.json"])["pins"]
    dual = "a" in board
    top = "dual.xum" if dual else "fanout.xum"
    sources = ("a", "b") if dual else ("source_in",)
    sinks = ("left", "right") if dual else tuple(f"tap{i}" for i in range(6))
    vectors = []
    for levels in product((0, 1), repeat=len(sources)):
        inputs = dict(zip(sources, levels, strict=True))
        expect = dict(zip(sinks, levels, strict=True)) if dual else dict.fromkeys(sinks, levels[0])
        vectors.append(json.dumps(dict(inputs=inputs, expect=expect)))
    data = {top:(HERE/top).read_bytes(), "rows.jsonl":"\n".join(vectors)+"\n"}
    reply = kit.invoke(kit.out/("sim-"+name), data, [top, "--sim", "rows.jsonl"])
    check("source vectors", json.loads(reply.splitlines()[-1])["checked"], len(vectors))
    # Toggle all eight physical inputs, including the ones the design never requested.
    # Inactive contacts must not affect any sample at an occupied observation point.
    for levels in product((0, 1), repeat=len(SOURCES)):
        values = dict(zip(SOURCES, levels, strict=True))
        observed = [values[recovered[TAPS.index(board[key])]] for key in sinks]
        wanted = [values[board[key]] for key in sources]
        check("decoded taps", observed, wanted if dual else wanted * 6)
    return 1 << len(SOURCES)


def faults(audit, kit, data, cases, region, ones, pull, ground, pre, main, oe, suppressed):
    def mid(name):
        return cases[name][0]["image.bit"][wire.ORAM:wire.TAIL]

    idle = mid("idle")
    for plane, index in (ground, pull["V11"]):
        damaged = page_flip(idle, plane, index)
        audit.reject("missing GPIO bits", 1, check_defaults, pins.pages(damaged), region, ones)
    # V11 = main 8 (1000), CLKPIN_SEL_0 = 0.  Flip main bit 0 to
    # switch to V12 without changing the CLKPIN_SEL_0 code.
    for ball, row, wrong in (("V11", 37, "V12"), ("V11", 20, "Y13"),
                             ("Y15", 49, "V12"), ("AA15", 49, "W12")):
        bad = pins.pages(page_flip(mid(ball), 0, row))
        dst = 3 if row == 49 else 2
        expected = cases[ball][1]
        audit.reject("corner sources", expected | {dst:wrong}, require_path, bad, pre, main, expected)
    # Flip a core inversion field and repair both the column and transport checks.
    bad = bytearray(cases["V11"][0]["image.bit"])
    x, y = oe["V11"][0]
    start = wire.ORAM + pins.SPAN + x*cram.STRIDE
    addr = raw.bit(x,y) - x*cram.PAYLOAD*8
    bad[start+28+addr//8] ^= 1 << (addr%8)
    if x not in suppressed:
        bad[start+908:start+912] = cram.plane(bytes(bad[start+28:start+908]))
    bad[start+914:start+916] = cram.modbus(bytes(bad[start:start+914]))
    core = cram.unpack(bytes(bad[wire.ORAM+pins.SPAN:wire.TAIL]), suppressed)
    audit.reject("OEIN V11", [1,1], polarity, core, oe)
    wire.inspect(kit, data, "flipped-oe", bytes(bad), {raw.bit(x,y):1})
    wire.inspect(kit, data, "restored-oe", cases["restore"][0]["image.bit"], {raw.bit(x,y):0})


def exercise(kit, audit, report, source, codec):
    upstream = subprocess.check_output(["git", "-C", source, "rev-parse", "HEAD"], text=True).strip()
    check("independent source", upstream, REVISIONS["mistral"].split("/")[-1])
    previous = kit.out.parent/"cv-options"
    info = json.loads((previous/"report.json").read_bytes())
    check("prior check", (info["revision"], info["status"]), (report["revision"], "pass"))
    report.update(upstream=upstream, board="not_run", timing="not_verified", complete_device="not_run")
    region, defaults, pull, ground, balls = gpio(source/"data", report)
    ports, oe, pre, main = corner(source/"data", balls)
    _, suppressed = cram.zones(audit)
    _, fields, idle = pins.reference(audit)
    check("source fixture", FAN["pins"], dict(source_in="V11", **{f"tap{i}":s for i,s in enumerate(TAPS)}))
    check("pull layout", [pins.wire_byte(pull[n][1])+wire.ORAM for n in ("V11", "Y13")], [24380,33772])
    compiled = kit.command(kit.out/"compile", {SOURCE:(HERE/"device.toml").read_bytes()},
                           "device", "compile", "data", "--out", "out")
    report["compile"] = compiled
    data = {PACK:(kit.out/"compile/work/out/device.pir.json").read_bytes()}
    check_pack(json.loads(data[PACK]), ports, oe, pull, pre, main, defaults, fields)
    cases = exercise_cases(kit, data, report)

    # Old blank regions: check that ignoring the GPIOs really fails.
    old = (previous/"idle/work/out/image.bit").read_bytes()
    audit.reject("missing GPIO bits", len(defaults), check_defaults,
                 pins.pages(old[wire.ORAM:wire.TAIL]), region, defaults)
    prior_core = cram.unpack(old[wire.ORAM+pins.SPAN:wire.TAIL], suppressed)
    mapping, _ = pins.core_oracle(kit.out.parent, report["revision"])
    clk = json.loads((kit.out.parent/"cv-window.json").read_bytes())
    bank = json.loads((kit.out.parent/"cv-bank/report.json").read_bytes())
    check("bank revision", (bank["revision"], bank["status"]), (report["revision"], "pass"))
    idle_routes = set(bank["columns"]["defaults"])
    check("default column selections", len(idle_routes), 6)
    oe_ones = {raw.bit(*pair[1]) for pair in oe.values()}
    report["deliveries"] = rows = []
    for name, (files, expected) in cases.items():
        native = files["image.bit"]
        wire.read_options(native)
        check(name+" ORAM", native[:wire.ORAM] == old[:wire.ORAM], True)
        check(name+" ending", native[wire.TAIL:] == old[wire.TAIL:], True)
        middle = native[wire.ORAM:wire.TAIL]
        words = pins.pages(middle)
        core = cram.unpack(middle[pins.SPAN:], suppressed)
        active = set(expected.values())
        check_defaults(words, region, defaults-{pull[n] for n in active})
        polarity(core, oe)
        recovered = require_path(words, pre, main, expected)

        # Look at every GPIO region (including padding), the 112-bit corner
        # and 16 OEIN addresses, not just bits changed from the previous run.
        control = reference(codec, kit.out/name, expected)
        check_words = pins.pages(control[wire.ORAM:wire.TAIL])
        check("corner transport", [w & 1 for w in words[:112]], [w & 1 for w in check_words[:112]])
        check("GPIO transport", asserted(words, region) == asserted(check_words, region), True)
        for pair in oe.values():
            for x, y in pair:
                offset = raw.bit(x, y) - x*cram.PAYLOAD*8
                byte = wire.ORAM + pins.SPAN + x*cram.STRIDE + 28 + offset//8
                check("OEIN transport", (control[byte] ^ native[byte]) >> (offset%8) & 1, 0)
        active_positions = asserted(words, region)
        check("other PRAM", sum(word.bit_count() for word in words), len(active_positions)
              + sum(word & 1 for word in words[:112]))
        if name == "idle":
            raw.changed(prior_core, core, oe_ones)
            check("idle corner", {i for i in range(112) if words[i] & 1}, idle)
            pair = raw.PAIR
            cv_select.replay(raw.extract(core, mapping, 19)[:4], clk["selectors"], clk["driver_inverted"],
                             {pair["x"]:pair["a"], pair["y"]:pair["b"]})
            samples = 64
        else:
            raw.changed(bytes(len(core)), core, idle_routes | oe_ones)
            link.reconcile(files, {dst:[ports[ball], TAPS[dst]] for dst,ball in recovered.items()})
            samples = simulate(kit, name, files, recovered)
        receipt = json.loads(files["report.json"])
        check("same package", receipt["data_sha256"], compiled["data_sha256"])
        rows.append(dict(name=name, bytes=len(native), sources=recovered, gpio_ones=len(active_positions),
                         samples=samples, compared_bits=len(region)+112+16))
    faults(audit, kit, data, cases, region, defaults, pull, ground, pre, main, oe, suppressed)
    report["diff"] = {}
    for before, after in (("dual", "swap"), ("Y15", "AA15")):
        files = [kit.out/name/"work/out/image.bit" for name in (before,after)]
        lines = subprocess.check_output([codec, "diff", cyclone.PART, *files], text=True, timeout=120).splitlines()
        prev, curr = (pins.pages(f.read_bytes()[wire.ORAM:wire.TAIL]) for f in files)
        difference = [f"pram {plane:02d}.{i:05d}: {prev[i] >> plane & 1} -> {curr[i] >> plane & 1}"
                      for plane in range(15) for i in range(pins.HEIGHT) if (prev[i] ^ curr[i]) >> plane & 1]
        check("Mistral source difference", lines, difference)
        if before == "dual":
            check("two premux changes", lines, ["pram 00.00020: 0 -> 1", "pram 00.00056: 1 -> 0"])
        report["diff"][before+"-"+after] = lines
    report.update(status="pass", restored=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("xumi", "out", "source", "codec"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    args.out.mkdir()
    audit = Audit()
    report = dict(revision=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                  status="failed", inputs=audit.inputs, rejections=audit.rejections)
    try:
        exercise(Kit(args.xumi, args.out, "interpreter"), audit, report, args.source, args.codec)
    except Exception as error:
        report["failure"] = str(error)
        raise
    finally:
        emit(args.out/"report.json", report)


if __name__ == "__main__":
    main()
