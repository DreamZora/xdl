"""Validate the uncompressed Cyclone V CRAM record segment, not an RBF."""

import argparse
from functools import lru_cache
import json
from pathlib import Path
import re
import struct
import subprocess
import tomllib

from experiments.stage196.harness import Kit, PACK, SOURCE, emit
from experiments.through197.kits.models import check_bundle
from . import cv_bank as raw, cv_logic as logic, cv_logic_link as link
from .common import Audit, check


HERE = Path(__file__).with_name("cv-transport")
COLUMNS = 7605
STRIDE = 916
PAYLOAD = 880
WORDS = struct.Struct("<220I")
FIRST = b"\x84\x3e\x01" + bytes(25)
LAST = b"\x42\x9f" + bytes(26)
MARKED = (1509, 1519)
LABELS = ("base-pair", "base-split_match", "base-crossing",
          "swap-pair", "edit-split_match", "swap-crossing",
          "alt-pair", "move-split_match", "source-crossing",
          "restore-pair", "restore-split_match", "restore-crossing")


@lru_cache(maxsize=512)
def modbus(data):
    value = 0xffff
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0xa001 if value & 1 else 0)
    return value.to_bytes(2, "little")


@lru_cache(maxsize=512)
def plane(data):
    # Write out the entire bit stream as a polynomial in descending order,
    # then take its remainder. This does not call the producer's shift loop.
    words = WORDS.unpack(data)
    stream = int("".join("1" if word & (1 << lane) else "0"
                         for lane in reversed(range(32)) for word in words), 2)
    value = (1 << (len(data) * 8)) ^ (stream << 32)
    while value.bit_length() > 32:
        value ^= 0x1f4acfb13 << (value.bit_length() - 33)
    return value.to_bytes(4, "little")


def zones(audit):
    source = audit.read("mistral", "libmistral/cvd-sx120f.cc")
    starts = list(map(int, re.findall(r"\d+", source.split("// no edcrc zones")[1].split("}")[0])))
    check("no-edcrc boundaries", starts, [318, 1121, 2099, 3059, 3491, 4174, 4940, 5862, 6530, COLUMNS])
    writer = audit.read("mistral", "libmistral/cv-files.cc")
    check("inclusive zone end", "di.noedcrc_zones[idx]) + 255" in writer, True)
    check("plane polynomial", "0xf4acfb13" in writer, True)
    disabled = {x for start in starts[:-1] for x in range(start, start + 256)}
    check("suppressed", len(disabled), 2304)
    check("CRC16/MODBUS", modbus(b"123456789").hex(), "374b")
    return starts[:-1], disabled


def unpack(image, disabled, raw_data=None):
    check("bytes", len(image), COLUMNS * STRIDE)
    result = bytearray()
    for x in range(COLUMNS):
        record = image[x*STRIDE:(x+1)*STRIDE]
        wanted = FIRST if not x else LAST if x == COLUMNS - 1 else bytes(28)
        check(f"prefix {x}", record[:28].hex(), wanted.hex())
        data = record[28:908]
        code = bytes(4) if x in disabled else plane(data)
        check(f"EDCRC {x}", record[908:912].hex(), code.hex())
        check(f"gap {x}", record[912:914].hex(), "0000")
        check(f"CRC16 {x}", record[914:].hex(), modbus(record[:914]).hex())
        if raw_data is not None:
            check(f"data {x}", data == raw_data[x*PAYLOAD:(x+1)*PAYLOAD], True)
        result.extend(data)
    if raw_data is not None:
        check("complete raw projection", result == raw_data, True)
    return bytes(result)


def inputs(label):
    action, design = label.split("-")
    binding = json.loads((raw.HERE / (design + ".json")).read_text())
    pins = binding["pins"]
    if action == "swap":
        a, b = ("x", "y") if design == "pair" else ("left_ref", "right_ref")
        pins[a], pins[b] = pins[b], pins[a]
    elif action == "alt":
        pins.update(a="GCLKFB.022.018.0000", b="RCLK.000.018.0016")
    elif action == "move":
        binding["pins"] = logic.pins(5, 0, 0)
    elif action == "source":
        pins["west"] = link.SEND[0][1]
    options = ()
    if design == "split_match":
        options = ("-P", "KEY=25" if action == "edit" else "KEY=9")
    name = design + ".xum"
    return {name: (raw.SOURCES[design] / name).read_bytes(), "pins.json": json.dumps(binding)}, name, options


def deliver(kit, data, label, directory):
    files, name, flags = inputs(label)
    root = kit.out / directory
    report = kit.command(root, {**data, **files}, "implement", name, "--seed", "1",
                         "--device-data", "data", "--pins", "pins.json", "--out", "out", *flags)
    bundle = {p.name: p.read_bytes() for p in (root / "work/out").iterdir()}
    check_bundle(report, bundle, files["pins.json"])
    check("timing", report["timing"], "not_verified")
    return bundle, report


def inspect(kit, data, label, image, *, altered=False, error=None):
    points = {0: False, raw.bit(1509, 1631): not altered, raw.bit(1519, 1631): False,
              COLUMNS * PAYLOAD * 8 - 1: False}
    flags = [a for n in points for a in ("--bit", str(n))]
    answer = kit.command(kit.out / ("inspect-" + label), {**data, "input.bit": bytes(image)},
                         "device", "inspect", "data", "--image", "input.bit", *flags,
                         reject=["E_DEVICE_INSPECT", error] if error else [])
    if error:
        return answer
    check("transfer", answer["image"], dict(bytes=len(image), packets=1, skipped=0, trimmed_bytes=0))
    for item, (n, expected) in zip(answer["matches"], points.items(), strict=True):
        check("recovered bit", (item["bit"], item["sent"], item["value"]), (n, True, expected))
    return points


def boundaries(kit, text, starts, disabled, original):
    # Change real data bits on both sides of every exclusion boundary.
    columns = [x for first in starts for x in (first-1, first, first+255, first+256)]
    markers = [raw.bit(x, 7023) for x in columns]
    ones = tomllib.loads(text.decode())["ones"]
    tagged = re.sub(rb"^ones = .*?$", b"ones = " + json.dumps(ones + markers).encode(), text, flags=re.M)
    files, _ = deliver(kit, {SOURCE: tagged}, "base-pair", "boundaries")
    image = files["image.bit"]
    expected = bytearray(original)
    for p in markers:
        check("unused marker", expected[p//8] & (1 << (p%8)), 0)
        expected[p//8] |= 1 << (p%8)
    unpack(image, disabled, expected)
    result = []
    for x in columns:
        record = image[x*STRIDE:(x+1)*STRIDE]
        check(f"active checksum {x}", record[908:912] != bytes(4), x not in disabled)
        result.append(dict(column=x, edcrc=record[908:912].hex(), modbus=record[914:].hex()))
    return result


def faults(kit, audit, data, original, raw_image, disabled):
    failures = {}

    def corrupt(x, index, *, repair_outer=True, repair_both=False):
        modified = bytearray(original)
        start = x * STRIDE
        modified[start+index] ^= 1
        if repair_both:
            modified[start+908:start+912] = plane(bytes(modified[start+28:start+908]))
        if repair_outer:
            modified[start+914:start+916] = modbus(bytes(modified[start:start+914]))
        return bytes(modified)

    # Corrupt the LSB of LUT row 9. The old EDCRC no longer matches.
    x, offset = divmod(raw.bit(1509, 1631) // 8, PAYLOAD)
    check("row 9 byte", (x, offset), (1509, 431))
    for label, col, pos, field, slc in (
        ("first", 0, 0, "prefix", slice(0, 28)),
        ("last", 7604, 1, "prefix", slice(0, 28)),
        ("data", x, 28 + offset, "EDCRC", slice(908, 912)),
        ("edcrc", x, 908, "EDCRC", slice(908, 912)),
        ("disabled", 318, 908, "EDCRC", slice(908, 912)),
        ("gap", 573, 913, "gap", slice(912, 914)),
        ("crc16", 574, 914, "CRC16", slice(914, 916)),
    ):
        bad = corrupt(col, pos, repair_outer=field != "CRC16")
        value = bad[col*STRIDE:(col+1)*STRIDE][slc].hex()
        audit.reject(f"{field} {col}", value, unpack, bad, disabled)
        failures[label] = inspect(kit, data, label, bad, error="invalid check field at byte")
    short = original[:-STRIDE]
    audit.reject("bytes", len(short), unpack, short, disabled)
    failures["short"] = inspect(kit, data, "short", short, error="invalid or truncated frame")
    # Legal wire format with the wrong circuit: native inspection should
    # expose the actual zero, not invent the expected configuration.
    wrong = corrupt(x, 28 + offset, repair_both=True)
    audit.reject(f"data {x}", False, unpack, wrong, disabled, raw_image)
    failures["valid_checks_wrong_row"] = inspect(kit, data, "altered", wrong, altered=True)
    failures["restored"] = inspect(kit, data, "restored", original)
    return failures


def exercise(kit, audit, report):
    starts, disabled = zones(audit)
    prior = kit.out.parent / "cv-bank"
    previous = json.loads((prior / "report.json").read_bytes())
    check("bare data", (previous["status"], previous["revision"]), ("pass", report["revision"]))
    check("bare deliveries", [d["label"] for d in previous["deliveries"]], list(LABELS))
    text = (HERE / "device.toml").read_bytes()
    receipt = report["compile"] = kit.command(kit.out / "pack", {SOURCE: text},
                                              "device", "compile", "data", "--out", "out")
    data = {PACK: (kit.out / "pack/work/out/device.pir.json").read_bytes()}
    package = json.loads(data[PACK])
    bare_pack = json.loads((prior / "pack/work/out/device.pir.json").read_bytes())
    # Both serialized device and bindings carry their envelope's own revision.
    for pack, identity in ((bare_pack, previous["compile"]), (package, receipt)):
        for section in ("device", "bindings"):
            check(section + " revision", pack[section]["revision"], identity["revision"])
    for section in ("graph", "bindings", "device"):
        omitted = {"graph": (), "bindings": ("revision",), "device": ("recipe", "revision")}[section]
        before = {k: v for k, v in bare_pack[section].items() if k not in omitted}
        after = {k: v for k, v in package[section].items() if k not in omitted}
        check("same physical " + section, before == after, True)
    frame, = package["device"]["recipe"]["frames"]
    records = frame["bank"]["records"]
    check("address count", len(records), COLUMNS)
    for x, row in enumerate(records):
        check(f"address {x}", row, dict(address=x, region=0, source=x*PAYLOAD*8))
    report.update(disabled=len(disabled), checked=COLUMNS-len(disabled), stride=STRIDE)
    baseline = {}
    results = report["deliveries"] = []
    for label in LABELS:
        previous_out = prior / label / "work/out"
        files, receipt_out = deliver(kit, data, label, label)
        check("delivery identity", receipt_out["data_sha256"], receipt["data_sha256"])
        for item in ("layout.json", "circuit.json"):
            check(label + " " + item, files[item] == (previous_out / item).read_bytes(), True)
        image = files["image.bit"]
        bare = (previous_out / "image.bit").read_bytes()
        unpack(image, disabled, bare)
        phase, design = label.split("-")
        if phase == "base":
            baseline[design] = image
        elif phase == "restore":
            check(label + " identical", image == baseline[design], True)
        if phase == "edit":
            original = baseline[design]
            touched = [i for i in range(COLUMNS) if
                       original[i*STRIDE:(i+1)*STRIDE] != image[i*STRIDE:(i+1)*STRIDE]]
            check("changed columns", touched, list(MARKED))
            report["logic_data_changes"] = [i for col in touched for i in
                range(col*STRIDE+28, col*STRIDE+908) if image[i] != original[i]]
            check("logical write offsets", report["logic_data_changes"], [1382703, 1391863])
            report["faults"] = faults(kit, audit, data, original,
                                      (prior / "base-split_match/work/out/image.bit").read_bytes(), disabled)
        results.append(dict(label=label, bytes=len(image), raw_bytes=len(bare), records=COLUMNS,
                            leading=image[:3].hex(), trailing=image[-STRIDE:][:3].hex()))
    report["boundaries"] = boundaries(kit, text, starts, disabled,
                                      (prior / "base-pair/work/out/image.bit").read_bytes())
    report.update(status="pass", rbf="not_run", board="not_run", timing="not_verified")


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
