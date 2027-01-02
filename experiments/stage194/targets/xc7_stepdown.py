"""Check Artix-7 bank-wide configuration independently of placement and packing."""
import argparse
import csv
from functools import cache
import json
from pathlib import Path
import struct
import subprocess

from experiments.stage196.harness import Kit, PACK, SOURCE, emit
from experiments.through197.kits.models import check_bundle
from . import artix, xc7_bank as bank, xc7_io as io, xc7_transport as packets
from .common import Audit, REVISIONS, check
from .xc7_combined import toggle
from .xray import pads
from .xray.__main__ import compare, tool

HERE = Path(__file__).with_name("xc7-stepdown")
BITREAD = "c9f02d8576042325425824647ab5555b1bc77833"
STEP = "LVCMOS12_LVCMOS15_LVCMOS18_SSTL135_SSTL15.STEPDOWN"
RECEIVE = "LVCMOS12_LVCMOS15_LVCMOS18.IN"
DRIVE = "LVCMOS15_LVCMOS18_LVCMOS25.DRIVE.I4"
TRIGGERS = [f"IOB_X0Y{y}" for y in io.ROWS]
INTERNAL = {"a": "tap_A3", "b": "tap_A5", "q": "tap_O6"}


def membership(audit, part, reader, read):
    # Same scope as X-Ray fasm2frames: all IOBs on tiles of *this package*
    # in the triggered bank, plus the HCLK tile named by this part.
    package = list(csv.DictReader(read(artix.PART+"/package_pins.csv").splitlines()))
    for kind in ("riob33", "hclk_ioi3"):
        for key, *tokens in map(str.split, read(f"segbits_{kind}.db").splitlines()):
            reader.features[key] = tokens

    def pad(row):
        tile, site = row["tile"], row["site"]
        data = reader.grid[tile]
        check("pin function", data["pin_functions"][site], row["pin_function"])
        check("usable "+site, site in data["prohibited_sites"], False)
        y = int(site.split("Y")[1]) % 2
        bits = data["bits"]["CLB_IO_CLK"]
        if "alias" in bits:
            check("singleton count", list(data["sites"]), [site])
            alias = bits["alias"]
            check("single-site alias", (alias["type"], alias["start_offset"], alias["sites"]),
                  ("LIOB33", 0 if y else 2, {"IOB33_Y0": f"IOB33_Y{y}"}))
            wrong, = reader.features[f"LIOB33.IOB_Y{1-y}."+STEP]
            audit.reject("local word", 2 if y else -1, artix.address, bits, wrong)
            token, = reader.features[f"LIOB33.IOB_Y{y}."+STEP]
            far, word, bit, value = artix.address(bits, token)
            check("singleton level", value, 1)
            return far, word, bit
        check("paired site", data["sites"][site], "IOB33S" if y else "IOB33M")
        (location, value), = reader.fields(tile, f"IOB_Y{y}."+STEP).items()
        check("paired level", value, 1)
        return location

    def hclk(number):
        tile = "HCLK_IOI3_" + part["iobanks"][number]
        bits = reader.fields(tile, "STEPDOWN")
        check("HCLK width", list(bits.values()), [1]*4)
        return tile, bits

    rows = [row for row in package if row["bank"] == "14"]
    sites = {row["site"] for row in rows}
    check("all bank tiles", {site for row in rows for site in reader.grid[row["tile"]]["sites"]}, sites)
    check("bank 14 pads", (len(rows), sites == {f"IOB_X0Y{y}" for y in range(50)}), (50, True))
    check("tile count", len({row["tile"] for row in rows}), 26)
    check("PUDC_B", [row["pin"] for row in rows if "PUDC_B" in row["pin_function"]], ["E18"])
    owners = {pad(row): row["site"] for row in rows}
    name, bank_bits = hclk("14")
    check("bank 14 clock", name, "HCLK_IOI3_X1Y26")
    owners.update(dict.fromkeys(bank_bits, name))
    check("distinct settings", len(owners), 54)
    check("lower singleton", owners[0x400027, 0, 31], "IOB_X0Y0")
    check("upper singleton", owners[0x400026, 100, 0], "IOB_X0Y49")
    other = {pad(row) for row in package if row["bank"] == "34" and row["pin"] in ("W4", "W5")}
    other.update(hclk("34")[1])
    check("other bank", (len(other), other.isdisjoint(owners)), (6, True))
    return owners, other


def adapt(reader, owners):
    # Keep the independently reconstructed route, enable and SLEW settings.
    # Replace only voltage-specific features, retaining explicit zero writes.
    differences = {}
    for y, ball in io.ROWS.items():
        tile = f"LIOB33_X0Y{y - 1 + y%2}"
        prefix = f"IOB_Y{y%2}."
        high = reader.fields(tile, prefix+("LVCMOS25_LVCMOS33_LVTTL.IN" if y < 27 else io.DRIVE))
        low = reader.fields(tile, prefix+(RECEIVE if y < 27 else DRIVE))
        settings = reader.sites[ball]
        check(ball+" baseline", high.items() <= settings.items(), True)
        check(ball+" bank alias", owners.keys().isdisjoint(settings.keys() | low.keys()), True)
        changes = {p for p in high.keys() | low.keys() if high.get(p, 0) != low.get(p, 0)}
        check(ball+" voltage changes", len(changes), 1 if y < 27 else 2)
        differences[ball] = changes
        for p in high:
            del settings[p]
        settings.update(low)
        settings.update(dict.fromkeys(owners, 1))
    return differences


def check_owners(reader, owners, packed):
    bindings = packed["bindings"]
    group, = bindings["groups"]
    check("bank name", group["name"], "bank14_stepdown")
    check("trigger sites", group["triggers"], TRIGGERS)
    expected = {}
    for loc, name in owners.items():
        role = "site" if name in TRIGGERS else "resource"
        index = reader.bit(loc)
        expected[index] = dict(bit=index, value=True, **{role: name})
    check("group writes", sorted(group["members"], key=lambda m: m["bit"]),
          [expected[k] for k in sorted(expected)])
    # The four package sites, LUT and 16 edges have the same topology as
    # the original four-pad control. Check the three internal probes separately.
    device = packed["device"]
    check("site count", len(device["sites"]), 8)
    wires = bindings["wires"]
    probes = {s["pad"]: [wires[v] for v in s["pins"].values()] for s in device["sites"][5:]}
    check("internal terminals", probes, {"tap_A3": ["CLBLL_L_A3"], "tap_A5": ["CLBLL_L_A5"],
                                         "tap_O6": ["INT_L_X2Y25.LOGIC_OUTS_L8"]})
    check("internal writes", [s["writes"] for s in device["sites"][5:]], [[], [], []])
    reader.check_package(dict(packed, device=dict(device, sites=device["sites"][:5])), io.NATURAL)
    return expected


def inspect(kit, data, label, raw, expected, active):
    flags = [arg for bit in expected for arg in ("--bit", str(bit))]
    response = kit.command(kit.out/("inspect-"+label), {**data, "input.bit": raw},
                           "device", "inspect", "data", "--image", "input.bit", *flags)
    for (index, member), item in zip(expected.items(), response["matches"], strict=True):
        check("transmitted", (item["bit"], item["sent"], item["value"]), (index, True, active))
        origin, = [o for o in item["owners"] if "group" in o]
        key = "member" if "site" in member else "resource"
        check("physical owner", origin, dict(group="bank14_stepdown", triggers=TRIGGERS, value=True,
                                             **{key: member.get("site", member.get("resource"))}))


def verify_bank(values, owners, other, enabled):
    check("other bank changed", len(other & values), 0)
    for loc, name in owners.items():
        check(name+" STEPDOWN", loc in values, enabled)


def solo(reader, files, pins, values):
    # The observations below are direct taps, with no selector outside the
    # tested boundary. Every occupied leg has exactly one legal path.
    paths = []
    for net, pad in pins.items():
        if pad == INTERNAL[net]:
            continue
        if pad == "K17":
            path = ["ILOGIC_X0Y25.D", "INT_L_X0Y25.LOGIC_OUTS_L18", "INT_L_X2Y25.EE2END0", "CLBLL_L_A3"]
        elif pad == "L17":
            path = ["ILOGIC_X0Y26.D", "INT_L_X0Y26.LOGIC_OUTS_L18", "INT_L_X2Y26.EE2END0",
                    "INT_L_X2Y25.SL1END0", "CLBLL_L_A5"]
        else:
            y = 28 if pad == "M18" else 27
            path = ["INT_L_X2Y25.LOGIC_OUTS_L8", "INT_L_X0Y25.WW2END0", "INT_L_X0Y27.NN2END1"]
            if y == 28:
                path.append("INT_L_X0Y28.NR1END1")
            path.extend([f"OLOGIC_X0Y{y}.D1", f"IOB_X0Y{y}.O"])
        paths.extend(zip(path, path[1:]))
    active = [edge for edge, fields in reader.edges.items() if io.selected(values, fields)]
    check("selected signal paths", sorted(active), sorted(paths))
    expected = set()
    for row, loc in enumerate(reader.lut):
        wanted = row >> 2 & 1 and not row >> 4 & 1
        check(f"single input row {row}", loc in values, bool(wanted))
        if wanted:
            expected.add(loc)
    for fields in ([reader.edges[path] for path in paths] +
                   [reader.sites[p] for p in pins.values() if p in reader.sites]):
        check("complete selector", io.selected(values, fields), True)
        expected.update(p for p, v in fields.items() if v)
    check("full projection", sorted(values ^ expected), [])
    binding = json.loads(files["report.json"])["device_bindings"]
    wires = binding["wires"]
    lookup = {(e["from"], e["index"]): (wires[e["from"]], wires[e["to"]]) for e in binding["switches"]}
    actual = [lookup[tuple(h)] for route in json.loads(files["layout.json"])["routes"].values() for h in route]
    check("reported routes", sorted(actual), sorted(paths))
    return dict(rows=64, signal_hops=len(paths))


def faults(audit, reader, raw, owners, other, voltage):
    # Keep ECC and the command checksum valid: reader failure must arise
    # from the selected hardware, not from damaged transport.
    payload, _ = packets.parse(raw)
    original = reader.ones(payload)
    u14 = (0x400027, 0, 31)
    check("U14 configuration bit", reader.bit(u14), 9306160)
    check("U14 FDRI byte", reader.inv.offsets[u14[0]], 1169580)
    check("U14 packet byte", len(packets.HEADER) + reader.inv.offsets[u14[0]], 1169640)
    hclk = {(0x400026, 50, 15), *((0x400027, 50, n) for n in (14, 15, 16))}
    check("shared HCLK words", {p for p in owners if owners[p] == "HCLK_IOI3_X1Y26"}, hclk)

    def packet(data, points):
        amended = bytes(toggle(reader.inv, data, *points))
        crc = struct.pack(">I", packets.checksum(amended))
        return raw[:len(packets.HEADER)] + amended + raw[-24:-20] + crc + raw[-16:]

    def inject(*points):
        stream = packet(payload, points)
        data, _ = packets.parse(stream)
        values = reader.ones(data)
        check("exact data faults", sorted(original ^ values), sorted(points))
        check("packet restoration", packet(data, points) == raw, True)
        return data, values

    def changed(*points):
        data, values = inject(*points)
        verify_bank(values, owners, other, True)
        return reader.decode(data, pads.BASE, False)

    for name in ("IOB_X0Y0", "IOB_X0Y49", "IOB_X0Y28", "IOB_X0Y44"):
        loc = next(p for p, target in owners.items() if target == name)
        audit.reject(name+" STEPDOWN", False, changed, loc)
    for loc in sorted(hclk):
        audit.reject("HCLK_IOI3_X1Y26 STEPDOWN", False, changed, loc)
    # Include both ends of the real frame sequence, the shared check word
    # and a second change in its frame. Region padding is not data.
    inject((0, 50, 31), u14, *sorted(hclk), (0x00c0017f, 100, 31))
    audit.reject("other bank changed", 1, changed, min(other))
    audit.reject("K17 receive", False, changed, *voltage["K17"])
    audit.reject("drive", False, changed, *voltage["M19"])
    enable = reader.selector(0, 27, "IMUX_L15", "GFAN1")
    audit.reject("enable leg", [], changed, *(p for p, value in enable.items() if value))


def exercise(kit, work, audit, report):
    @cache
    def read(path):
        return audit.read("xray", "artix7/"+path)

    # Use the upstream reader from this workflow, never a fresh external
    # producer or a bitstream fragment in Xumi's inputs.
    baseline = kit.out.parent/"xc7-transport"
    prior = json.loads((baseline/"xray-pads.json").read_bytes())
    check("baseline", (prior["revision"], prior["status"], prior["database"], prior["bitread"]),
          (report["revision"], "pass", REVISIONS["xray"], BITREAD))
    source = work/".worktrees"/"upstream"/("prjxray-"+BITREAD[:8])
    check("X-Ray source", subprocess.check_output(["git", "-C", source, "rev-parse", "HEAD"], text=True).strip(),
          BITREAD)
    part = artix.part_record(read)
    artix.part_id(part)
    grid = json.loads(read("xc7a50t/tilegrid.json"))
    reader = io.Reader(bank.Inventory(bank.addresses(audit)), read, grid)
    owners, other = membership(audit, part, reader, read)
    voltage = adapt(reader, owners)
    report["membership"] = {str(reader.bit(loc)): name for loc, name in sorted(owners.items())}
    report["guard_bits"] = sorted(reader.bit(loc) for loc in other)
    data = (HERE/"device.toml").read_bytes()
    receipt = report["compile"] = kit.command(kit.out/"compile", {SOURCE: data},
                                              "device", "compile", "data", "--out", "out")
    packed = {PACK: (kit.out/"compile/work/out/device.pir.json").read_bytes()}
    indices = check_owners(reader, owners, json.loads(packed[PACK]))
    bridge = json.loads((HERE/"internal.json").read_bytes())
    check("internal pins", bridge["pins"], INTERNAL)
    board = json.loads((io.HERE/"pins.json").read_bytes())
    check("ball bindings", board["pins"], pads.BASE)
    design = (io.HERE/io.TOP).read_bytes()
    deliveries = report["deliveries"] = {}

    def deliver(label, pins, changed=False, *, source=False, matched=False):
        folder = kit.out/label
        binding = json.dumps(dict(board, pins=pins))
        reply = kit.command(folder, {**({SOURCE: data} if source else packed), io.TOP: design,
                                     "pins.json": binding}, "implement", io.TOP, "--pins", "pins.json",
                            "--device-data", "data", "--seed", "1", "--out", "out", "-P", "CHANGE="+str(changed).lower())
        path = folder/"work/out"
        files = {p.name: p.read_bytes() for p in path.iterdir()}
        check_bundle(reply, files, binding)
        if not source:
            check("compiled identity", reply["data_sha256"], receipt["data_sha256"])
        image = files["image.bit"]
        payload, crc = packets.parse(image)
        tokens = tool(work/"build/bitread", path/"image.bit", work/("step-"+label+".frames"))
        record = deliveries[label] = compare(tokens, reader.inv, payload)
        recovered = pads.from_dump(tokens, reader.inv, payload)
        values = reader.ones(recovered)
        used = set(pins.values()) & reader.sites.keys()
        verify_bank(values, owners, other, bool(used))
        record.update(pins=pins, bytes=len(image), crc32c=f"{crc:08x}", used_pads=len(used),
                      unused_programmed=50-len(used) if used else 0, stepdown_bits=54 if used else 0)
        if matched:
            result = reader.decode(recovered, pins, changed)
            ports = io.reconcile(files, pins, result, io.NATURAL)
            control, _ = packets.parse((baseline/("io-"+label)/"work/out/image.bit").read_bytes())
            expected = set(owners).union(*(voltage[ball] for ball in used))
            check("58 changed data bits", len(expected), 58)
            check("changed positions", sorted((reader.ones(control) ^ values) ^ expected), [])
            record.update(ports=ports, init=result["init"], rows=result["rows"], voltage_changes=len(expected))
        else:
            record.update(solo(reader, files, pins, values))
        inspect(kit, packed, label, image, indices, bool(used))
        return files

    idle = deliver("idle", INTERNAL)
    for role, ball in (("a", "K17"), ("b", "L17"), ("q", "M19"), ("q", "M18")):
        deliver("only-"+ball, {**INTERNAL, role: ball})
    back = deliver("idle-again", INTERNAL)
    check("idle rollback", idle == back, True)
    for name, pins, change in pads.cases():
        current = deliver(name, pins, change, source=name == "direct", matched=True)
        if name == "direct":
            first = current
            faults(audit, reader, first["image.bit"], owners, other, voltage)
            broken = data.replace(b'resource="IOB_X0Y0"', b'resource="UNKNOWN"', 1)
            report["unknown"] = kit.command(kit.out/"unknown", {SOURCE: broken}, "device", "compile", "data",
                                             "--out", "out", reject=["E_DEVICE_DATA", "UNKNOWN"])
        elif name == "restore":
            for key in ("image.bit", "layout.json", "circuit.json"):
                check("restore "+key, current[key] == first[key], True)
    report.update(status="pass", restored=True, start_command=False, timing="not_verified", board="not_run")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xumi", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("xray", type=Path)
    args = parser.parse_args()
    args.out.mkdir()
    audit = Audit()
    report = dict(revision=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                  database=REVISIONS["xray"], bitread=BITREAD, inputs=audit.inputs,
                  rejections=audit.rejections, status="failed")
    try:
        exercise(Kit(args.xumi, args.out, "interpreter"), args.xray, audit, report)
    except Exception as error:
        report["failure"] = str(error)[:800]
        raise
    finally:
        emit(args.out/"report.json", report)


if __name__ == "__main__":
    main()
