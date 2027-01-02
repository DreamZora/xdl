"""Check every XC7A35T FDRI slot from a pinned public address map and raw bytes."""

import argparse
import json
from pathlib import Path
import subprocess

from experiments.stage196.harness import Kit, PACK, SOURCE, emit
from . import artix, xc7_transfer as local, xc7_window
from .common import Audit, check
from .xc7_transfer import WORDS, ecc


DEVICE = Path(__file__).with_name("xc7-bank") / "device.toml"
DATA_BITS = 101 * 32 - 13
FIRST, LAST = 0x00400110, 0x00400123
PINS = local.PINS["pins"]


def addresses(audit):
    part = json.loads(audit.read("xray", f"artix7/{artix.PART}/part.json"))
    artix.part_id(part)
    # Numeric FAR order differs from both the JSON key order and a traversal
    # by clock region first. One region ends when any high FAR field changes.
    rows = {}
    for half, side in part["global_clock_regions"].items():
        for row, data in side["rows"].items():
            for bus, table in data["configuration_buses"].items():
                block = ("CLB_IO_CLK", "BLOCK_RAM").index(bus)
                bottom = ("top", "bottom").index(half)
                prefix = block << 23 | bottom << 22 | int(row) << 17
                columns = table["configuration_columns"]
                rows[prefix] = [
                    prefix | col << 7 | minor
                    for col in range(len(columns))
                    for minor in range(columns[str(col)]["frame_count"])
                ]
    regions = [rows[k] for k in sorted(rows)]
    check("real frames by region", list(map(len, regions)), [1532, 1320, 1532, 384, 256, 384])
    check("columns", sum(far % 128 == 0 for region in regions for far in region), 134)
    return regions


class Inventory:
    def __init__(self, regions):
        self.regions = regions
        self.indices = {}
        self.offsets = {}
        self.pads = []
        offset = 0
        for region in regions:
            for far in region:
                self.indices[far] = len(self.indices)
                self.offsets[far] = offset
                offset += WORDS.size
            self.pads.append(offset)
            offset += 2 * WORDS.size
        check("unique frames", len(self.indices), 5408)
        check("transfer size", offset, 2189680)
        self.size = offset
        self.bits = len(self.indices) * DATA_BITS
        self.start = self.offsets[FIRST]
        self.end = self.offsets[LAST] + WORDS.size
        check("two-tile projection", (self.start, self.end), (1189376, 1197456))

    def records(self, device):
        check("logical bits", device["bits"], self.bits)
        frame, = device["recipe"]["frames"]
        records = frame["bank"]["records"]
        check("record count", len(records), len(self.indices))
        for index, region in enumerate(self.regions):
            for far in region:
                i = self.indices[far]
                check(f"FAR {i}", records[i]["address"], far)
                check(f"region {i}", records[i]["region"], index)
                check(f"source {i}", records[i]["source"], i * DATA_BITS)

    def read(self, image, *, tagged=False):
        check("bytes", len(image), self.size)
        for i, pad in enumerate(self.pads):
            check(f"pad {i}", image[pad:pad + 808].count(0), 808)
        for far, offset in self.offsets.items():
            words = list(WORDS.unpack_from(image, offset))
            check(f"ECC {far:08x}", words[50] & 0x1fff, ecc(words))
            words[50] &= ~0x1fff
            if tagged:
                check(f"tag {far:08x}", words[0], 0x80000000 | (self.indices[far] + 1))
                check(f"tail {far:08x}", words[100], 0x80000000)
                words[0] = words[100] = 0
            if FIRST <= far <= LAST:
                words[51] = words[52] = 0
            check(f"outside {far:08x}", sum(words), 0)

    def replay(self, reader, image, code):
        self.read(image)
        # Use the projection's actual region-end pad, not the next column.
        pad = self.pads[2]
        window = image[self.start:self.end] + image[pad:pad + 808]
        return reader.replay(window, PINS, code)

    def delta(self, before, after):
        expected = bytearray(before)
        edits = []
        for far in (LAST - 1, LAST):
            start = self.offsets[far]
            words = list(WORDS.unpack_from(before, start))
            words[51] ^= 1 << 15
            words[50] = ecc(words)
            WORDS.pack_into(expected, start, *words)
            edits.append(dict(far=far, word=51, bit=15, byte=start + 206, ecc=words[50]))
        check("only two data bits and ECC", after == expected, True)
        return edits

    def points(self, code):
        points = {0: False, self.bits - 1: False}
        for row, far in ((8, LAST), (9, LAST - 1)):
            bit = self.indices[far] * DATA_BITS + 51 * 32 - 13 + 15
            points[bit] = code != row
        return points


def inspect(kit, name, source, image, points):
    args = [arg for bit in points for arg in ("--bit", str(bit))]
    result = kit.command(kit.out / name, {**source, "raw.bit": image},
                         "device", "inspect", "data", "--image", "raw.bit", *args)
    check("image", result["image"], dict(bytes=len(image), packets=1, skipped=0, trimmed_bytes=0))
    for (bit, value), match in zip(points.items(), result["matches"], strict=True):
        check("readback", (match["bit"], match["value"], match["sent"]), (bit, value, True))
    return points


def swap(image, a, b):
    result = bytearray(image)
    result[a:a + WORDS.size] = image[b:b + WORDS.size]
    result[b:b + WORDS.size] = image[a:a + WORDS.size]
    return result


def faults(kit, audit, inv, reader, image, source):
    errors = {}
    damaged = bytearray(image)
    damaged[inv.pads[0]] = 1
    broken = bytearray(image)
    broken[203] ^= 1
    for name, value, data, why in (
        ("bytes", inv.size - WORDS.size, image[:-WORDS.size], "invalid or truncated frame"),
        ("pad 0", 807, damaged, f"invalid check field at byte {inv.pads[0]}"),
        ("ECC 00000000", 1, broken, "invalid check field at byte 203"),
    ):
        audit.reject(name, value, inv.read, data)
        errors[name] = kit.command(kit.out / ("bad-" + name.replace(" ", "-")),
                                   {**source, "raw.bit": bytes(data)}, "device", "inspect", "data",
                                   "--image", "raw.bit", reject=["E_DEVICE_INSPECT", why])

    # Two canonical images: the transport layer is not a behavior checker.
    tail = bytearray(image)
    end = inv.offsets[0x00c0017f]
    words = list(WORDS.unpack_from(image, end))
    words[100] |= 1 << 31
    words[50] = ecc(words)
    WORDS.pack_into(tail, end, *words)
    audit.reject("outside 00c0017f", 1 << 31, inv.read, tail)
    inspect(kit, "altered-tail", source, bytes(tail), {inv.bits - 1: True})
    altered = swap(image, inv.offsets[LAST - 1], inv.offsets[LAST])
    audit.reject("output row 33 spare 0", 1, inv.replay, reader, altered, 8)
    return errors


def ordinal_probe(kit, audit, inv, source, original):
    # Complement the address check: no addresses are sent in the payload.
    # Mark each logical frame without reading the candidate's source ranges.
    marks = []
    for i in range(len(inv.indices)):
        start = i * DATA_BITS
        marks.extend(start + j for j in range(13) if (i + 1) & (1 << j))
        marks.extend((start + 31, start + DATA_BITS - 1))
    data = {SOURCE: ("ones = " + json.dumps(marks) + "\n").encode() + source[SOURCE]}
    tagged = local.deliver(kit, kit.out / "tagged", data, PINS, 8, 1)["image.bit"]
    inv.read(tagged, tagged=True)
    for far in range(FIRST, LAST + 1):
        start = inv.offsets[far] + 51 * 4
        check(f"tagged logic {far:08x}", tagged[start:start + 8] == original[start:start + 8], True)
    bad = swap(tagged, 0, inv.offsets[0x00c0017f])
    audit.reject("tag 00000000", 0x80000000 | len(inv.indices), lambda: inv.read(bad, tagged=True))
    return dict(distinct_frames=len(inv.indices), marker_bits=len(marks), payload_bytes=len(tagged))


def exercise(kit, audit, report):
    inv = Inventory(addresses(audit))
    report["geometry"] = [
        dict(first=f"{row[0]:08x}", last=f"{row[-1]:08x}", count=len(row), pad_byte=pad)
        for row, pad in zip(inv.regions, inv.pads, strict=True)
    ]
    # The earlier oracle also audits the eight-site quota in the local graph.
    window = Path(__file__).with_name("xc7-window") / "device.toml"
    kit.command(kit.out / "window", {SOURCE: window.read_bytes()}, "device", "compile",
                "data", "--out", "out")
    graph = json.loads((kit.out / "window/work/out/device.pir.json").read_bytes())
    ports, tables, paths, _, _, _, selectors = xc7_window.oracle(audit, graph)
    reader = local.Oracle(ports, tables, paths, selectors)
    source = {SOURCE: DEVICE.read_bytes()}
    report["compile"] = kit.command(kit.out / "pack", source, "device", "compile",
                                    "data", "--out", "out")
    packed = {PACK: (kit.out / "pack/work/out/device.pir.json").read_bytes()}
    inv.records(json.loads(packed[PACK])["device"])
    wrong = packed[PACK].replace(b'"address":0,"source":0', b'"address":64,"source":0', 1)
    audit.reject("FAR 0", 64, inv.records, json.loads(wrong)["device"])
    report["wrong_package"] = kit.command(kit.out / "wrong-address", {PACK: wrong}, "device",
                                          "check", "data", reject=["device: canonical"])

    deliveries = report["deliveries"] = []
    images = {}
    for phase, code in (("base", 8), ("edited", 9), ("restored", 8)):
        for kind, inputs in (("direct", source), ("packed", packed)):
            label = f"{phase}-{kind}"
            files = local.deliver(kit, kit.out / label, inputs, PINS, code, 1)
            image = files["image.bit"]
            decoded = inv.replay(reader, image, code)
            local.reconcile(files, decoded, 1)
            points = inspect(kit, "inspect-" + label, inputs, image, inv.points(code))
            check(label + " identity", image == images.setdefault(code, image), True)
            deliveries.append(dict(label=label, code=code, bytes=len(image), points=points, **decoded))
        if phase == "edited":
            report["edits"] = inv.delta(images[8], images[9])
            report["native_rejections"] = faults(kit, audit, inv, reader, images[8], source)
            report["ordinal_probe"] = ordinal_probe(kit, audit, inv, source, images[8])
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
