"""Interleave logic, dual crossings and block RAM on one isolated XC7 package."""

import argparse
import json
from pathlib import Path
import subprocess

from experiments.stage196.harness import Kit, PACK, SOURCE, emit
from experiments.through197.kits.models import check_bundle
from . import xc7_bank as bank, xc7_link as link, xc7_storage as ram, xc7_transfer as local, xc7_window
from .common import Audit, check
from .xc7_transfer import WORDS, ecc

HERE = Path(__file__).with_name("xc7-combined")
PART = "xc7a35tcpg236-1-observation"
LINK_SEGMENTS = ((0x100, 36), (0x400100, 36))


def project(inventory, image, segments):
    """Keep the actual region-end pads. Each local reader checks all retained words and ECC."""
    check("transfer bytes", len(image), inventory.size)
    for i, pad in enumerate(inventory.pads):
        check(f"pad {i}", image[pad:pad+808].count(0), 808)
    active = {far for start, count in segments for far in range(start, start + count)}
    for far, offset in inventory.offsets.items():
        if far not in active:
            check(f"inactive {far:08x}", any(image[offset:offset + WORDS.size]), False)
    parts = []
    for start, count in segments:
        first = inventory.offsets[start]
        end = inventory.offsets[start + count - 1] + WORDS.size
        pad = next(offset for offset in inventory.pads if offset >= end)
        parts.extend((image[first:end], image[pad:pad+808]))
    return b"".join(parts)


def toggle(inventory, image, *positions):
    changed = bytearray(image)
    for far, word, bit in positions:
        offset = inventory.offsets[far]
        data = list(WORDS.unpack_from(changed, offset))
        data[word] ^= 1 << bit
        # The check field shares word 50 with 19 real configuration bits.
        # Preserve those bits even when the edit itself targets this word.
        data[50] &= ~0x1fff
        data[50] |= ecc(data)
        WORDS.pack_into(changed, offset, *data)
    return changed


def reference(audit, inventory, package, report):
    inventory.records(package["device"])
    # The original quota test is specific to LUT sites. X-Ray, not this
    # projection of the candidate, supplies its wiring and INIT locations.
    sites = package["device"]["sites"]
    lut_sites = [s for s in sites if s["kind"] == "lut"]
    check("LUT sites", len(lut_sites), 12)
    bindings = package["bindings"]
    quota = {"device": {"sites": lut_sites}, "bindings": bindings}
    ports, tables, paths, _, _, _, selectors = xc7_window.oracle(audit, quota)
    logic = local.Oracle(ports, tables, paths, selectors)
    crossing = link.reference(audit, report)
    storage = ram.reference(audit, report)
    check("alarm binding", crossing.pins(0, 0), link.PINS["pins"])
    check("store binding", ram.bindings(ram.CHOICES["upper"]), ram.PINS["pins"])

    def source(far, word, bit):
        return inventory.indices[far] * bank.DATA_BITS + word * 32 + bit - (13 if word > 50 else 0)

    def y25(pos):
        minor, bit = divmod(pos, 64)
        return 0x400114 + minor, 51 + bit // 32, bit % 32

    # Check every logical field, including unobserved zeroes in sparse RAM.
    wires = bindings["wires"]
    expected = {name: [y25(p) for p in rows] for name, rows in tables.items()}
    expected.update(crossing.tables)
    expected["RAMB18_X0Y3"] = [p for row in storage.table for p in row]
    occupied = set()
    lut_ports = ports | crossing.ports
    for site in sites:
        name = site["name"]
        check(name + " resource", [bindings["resources"][i] for i in site["resources"]], [name])
        if name not in expected:
            check(name + " terminal", [wires[v] for v in site["pins"].values()], [name])
            continue
        actual = {k: wires[v] for k, v in site["pins"].items()}
        if name == "RAMB18_X0Y3":
            check("RAM ports", actual, storage.ports)
            check("mode", sorted(site["writes"]), sorted(2 * source(*p) + v for p, v in storage.mode.items()))
        else:
            check(name + " pins", actual, lut_ports[name])
        positions = expected.pop(name)
        check(name + " field count", len(site["params"]), len(positions))
        for i, (field, pos) in enumerate(zip(site["params"], positions, strict=True)):
            check(f"{name}[{i}]", field, [2 * source(*pos) + 1])
            check("parameter alias", pos in occupied, False)
            occupied.add(pos)
    check("unmatched sites", sorted(expected), [])
    check("data fields", len(occupied), 12 * 64 + ram.BITS)

    # The Y25 transfer exposes only the third input of each LUT for
    # programmable feedback. Decoding still considers all upstream choices.
    third = {terminals[2] for terminals in logic.inlets.values()}
    switches = {pair: {y25(k): v for k, v in fields.items()}
                for pair, fields in paths.items() if not fields or pair[1] in third}
    switches.update({pair: {entry[:3]: entry[3] for entry in fields}
                     for pair, fields in crossing.edges.items()})
    switches.update(storage.edges)
    check("supported switches", len(switches), 182)
    graph = package["graph"]
    for src, outgoing in zip(wires, graph["edges"], strict=True):
        for edge in outgoing:
            pair = src, wires[edge["to"]]
            check(f"direction {pair}", pair in switches and not edge["invert"], True)
            writes = switches.pop(pair)
            check("route overlaps parameters", occupied.isdisjoint(writes), True)
            start = edge["start"]
            check(str(pair), sorted(graph["writes"][start:start + edge["count"]]),
                  sorted(2 * source(*p) + v for p, v in writes.items()))
    check("unmatched connections", sorted(switches), [])
    report["parameter_bits"] = len(occupied)
    return logic, crossing, storage


def deliver(kit, receipt, packed, label, design, flags, *, rows=None, mixed=False):
    name = design.TOP
    binding = json.loads((HERE / Path(name).with_suffix(".json")).read_bytes())
    check(name + " binding", binding, dict(design.PINS, part=PART))
    if mixed:
        binding["pins"] = ram.bindings(ram.CHOICES["mixed"])
    pins = json.dumps(binding)
    dest = kit.out / label
    inputs = {PACK: packed, name: (design.HERE / name).read_bytes(), "pins.json": pins}
    if rows is not None:
        inputs["rows.hex"] = ram.contents(rows)
    report = kit.command(dest, inputs, "implement", name, "--device-data", "data",
                         "--pins", "pins.json", "--seed", "1", "--out", "out", *flags)
    files = {f.name: f.read_bytes() for f in (dest / "work/out").iterdir()}
    check_bundle(report, files, pins)
    for key in ("part", "package", "revision", "data_sha256"):
        check("identical package " + key, report[key], receipt[key])
    return files, binding["pins"]


def exercise(kit, audit, report):
    inventory = bank.Inventory(bank.addresses(audit))
    receipt = report["compile"] = kit.command(kit.out / "pack", {SOURCE: (HERE / "device.toml").read_bytes()},
                                              "device", "compile", "data", "--out", "out")
    check("inventory", [receipt[k] for k in ("part", "package", "wires", "sites", "switches", "bits")],
          [PART, "internal-no-pads", 301, 150, 182, inventory.bits])
    packed = (kit.out / "pack/work/out/device.pir.json").read_bytes()
    logic, crossing, storage = reference(audit, inventory, json.loads(packed), report)

    sparse = [0] * 1024
    for row, lane in ((0, 0), (0, 8), (7, 9), (8, 17), (1016, 0), (1023, 16), (1023, 17)):
        sparse[row] |= 1 << lane
    check("input rows", [int(x, 16) for x in (ram.HERE / "sparse.hex").read_text().splitlines()], sparse)
    edited = sparse[:-1] + [1 << 16]
    runs = report["deliveries"] = []
    initial = {}

    def submit(phase, module, setting):
        label = phase + "-" + Path(module.TOP).stem
        if module == local:
            files, pins = deliver(kit, receipt, packed, label, module, ("-P", f"CODE={setting}"))
            result = inventory.replay(logic, files["image.bit"], setting)
            local.reconcile(files, result, 1)
        elif module == link:
            files, pins = deliver(kit, receipt, packed, label, module, ("-P", f"SOUTH_OK={setting}"))
            window = project(inventory, files["image.bit"], LINK_SEGMENTS)
            result = crossing.decode(window, pins, setting)
            link.reconcile(files, result, 1)
        else:
            files, pins = deliver(kit, receipt, packed, label, module, ("--image", "DATA=rows.hex"),
                                  rows=setting, mixed=phase == "mixed")
            window = project(inventory, files["image.bit"], ram.SEGMENTS)
            words, sources = ram.compare_rows(storage, window, pins, setting)
            ram.reconcile(files, 1, words, sources)
            result = dict(sources=sources, tail=words[-8:], replay=ram.replay(words, setting))
        if phase == "base":
            initial[module] = files
        elif phase == "restore":
            for key in ("image.bit", "layout.json", "circuit.json"):
                check(label + " " + key, files[key] == initial[module][key], True)
        runs.append(dict(label=label, bytes=len(files["image.bit"]), **result))
        return files["image.bit"]

    key = submit("base", local, 8)
    alarms = submit("base", link, 9)
    store = submit("base", ram, sparse)
    report["logic_delta"] = inventory.delta(key, submit("edit", local, 9))
    report["alarm_delta"] = [(0x400122, 99, 7), (0x400122, 99, 15)]
    check("alarm delta", submit("edit", link, 41) == toggle(inventory, alarms, *report["alarm_delta"]), True)
    report["ram_delta"] = [(ram.RAM + 127, 17, 31)]
    changed = submit("edit", ram, edited)
    check("DIP1 delta", changed == toggle(inventory, store, *report["ram_delta"]), True)
    mixed = submit("mixed", ram, sparse)
    start = inventory.offsets[ram.CLB]
    end = start + 28 * WORDS.size
    check("only controls changed", (store[:start] == mixed[:start], store[start:end] != mixed[start:end],
                                    store[end:] == mixed[end:]), (True, True, True))

    # Inject faults into the full payload, repairing ECC before independent readback.
    residual = toggle(inventory, key, (0x400122, 99, 7))
    audit.reject("outside 00400122", 128, inventory.read, residual)
    contaminated = toggle(inventory, alarms, (ram.RAM, 0, 0))
    audit.reject("inactive 00c00000", True, project, inventory, contaminated, LINK_SEGMENTS)
    wrong = toggle(inventory, alarms, (0x40010d, 99, 7), (0x40010e, 99, 7))
    audit.reject("north origin", "INT_L_X2Y49.LOGIC_OUTS_L8", crossing.decode,
                 project(inventory, wrong, LINK_SEGMENTS), link.PINS["pins"], 9)
    audit.reject("row 1023", 0x10000, ram.compare_rows, storage,
                 project(inventory, changed, ram.SEGMENTS), ram.PINS["pins"], sparse)
    stale = {PACK: packed, local.TOP: (local.HERE / local.TOP).read_bytes(),
             "pins.json": (local.HERE / "pins.json").read_bytes()}
    report["wrong_part"] = kit.command(kit.out / "wrong", stale, "implement", local.TOP,
                                       "--pins", "pins.json", "--device-data", "data", "--out", "out",
                                       "--seed", "1", reject=["part/package mismatch"])
    submit("restore", local, 8)
    submit("restore", link, 9)
    submit("restore", ram, sparse)
    report.update(status="pass", full_bitstream="not_run", board="not_run", timing="not_verified")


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
