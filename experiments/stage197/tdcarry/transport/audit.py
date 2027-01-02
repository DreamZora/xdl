"""Check the native measurement fragment without using the producer's codec."""
from itertools import combinations
import json
from pathlib import Path
import re
import sys

from frames import CASES as HISTORY, check, crc16, crc32, parse
from pins import changes
from projection import frames
from readback import reject

SLOTS = dict(F0=3, C2=4, C3=5, C7=6, C8=7, C1=8, CA=9, C4=10, F1=11, F7=-7)
MARK = b"# Xumi observation only - no sync or startup settings"
CHECKS = ("Bitstream CRC", "Transfer CRC")


def unpack(body):
    parts = []
    cursor = 0
    while cursor < len(body):
        index = len(parts)
        bits = int.from_bytes(body[cursor:cursor+2], "big")
        check(bits > 0 and bits % 8 == 0, f"bit count {index}")
        cursor += 2
        end = cursor + bits//8
        check(end <= len(body), f"truncated {index}")
        parts.append(body[cursor:end])
        cursor = end
    return parts


def field(header, name):
    values = re.findall(rb"^# "+name.encode()+rb": ([01]{32})$", header, re.M)
    check(len(values) == 1, name+" format")
    return values[0]


def checksums(header):
    return tuple(int(field(header, key)[::-1], 2) for key in CHECKS)


def decode(fragment, tag):
    header, sep, body = fragment.partition(b"\n\n")
    check(header.splitlines()[0] == MARK and sep and len(header) == 198, "fragment header")
    packets = unpack(body)
    check(len(packets) == 1273, "block count")
    for index, (opcode, data) in enumerate((
        (0xf0, 0x06014c35), (0xc7, 1259 << 16 | 488), (0xc8, 1152),
        (0xc1, int.from_bytes(tag, "big")), (0xf1, 0)
    )):
        packet = packets[index]
        size = 8 if opcode == 0xf1 else 10
        check(len(packet) == size and packet[:4] == bytes([opcode, 0, 0, size-4]), "command")
        check(crc16(packet[:-2]) == int.from_bytes(packet[-2:], "big"), "command CRC")
        check(int.from_bytes(packet[4:-2], "big") == data, f"register {opcode:02x}")
    check(int(field(header, "USER CODE"), 2) == int.from_bytes(tag,"big"), "user code")
    data = frames(body[58:624528])
    check(packets[-8] == bytes(15) and packets[-7] == bytes.fromhex("f70000040000e8aa"),
          "gap or end")
    check(packets[-6:] == [b"\xff"*16]*2 + [bytes(1162)]*4, "tail")
    check(len(body) == 629247 and len(fragment) == 629447, "fragment length")
    sums = checksums(header)
    for found, name, payload in zip(sums, CHECKS, (b"".join(packets), body), strict=True):
        check(crc32(payload) == found, name)
    return packets, data, sums


def command_values(raw):
    header, _, body = raw.partition(b"\n\n")
    blocks = unpack(body)
    check(len(blocks) == 1280, "TD block count")
    values = {name: blocks[slot][4:-2] for name, slot in SLOTS.items()}
    code = int.from_bytes(values["C1"], "big")
    text = field(header, "USER CODE")
    return values, code == int(text,2), code == int(text[::-1],2)


def settings(root):
    report = root.with_suffix(".log").read_text(errors="replace")
    items = report.split("Print Bitgen Property\n")[1:]
    check(len(items) == 2, "parameter logs")
    for item in items:
        keys = {}
        for line in item.splitlines()[3:]:
            if "|" not in line:
                break
            key, value, default, _ = line.split("|")
            keys[key.split()[-1]] = (value.strip(), default.strip())
        check(keys and all(a == b for a,b in keys.values()), "non-default property")
        check(keys.keys() == {"bin", "gen_mask", "tcl_afterstep", "tcl_beforestep",
                              "time_info", "unused_io_status", "version"}, "property names")
        check(keys["version"][0] == "0x00" and keys["unused_io_status"][0] == "pullup",
              "original bitgen property")
    recipe = root.with_suffix(".tcl").read_text()
    check("measure bitgen {bitgen -bit ./design.bit}" in recipe and "set_param bitgen" not in recipe,
          "bitgen flags")


def inventory(group):
    records = [command_values(raw) for raw in group.values()]
    result = dict(files=len(records), distinct={}, forward=sum(v for _,v,_ in records),
                  reverse=sum(v for _,_,v in records))
    for key in SLOTS:
        result["distinct"][key] = len({values[key] for values,_,_ in records})
    return result


def survey(output):
    archived, pads = {}, {}
    for design, strategy, seed in HISTORY:
        root = Path("/old", design, f"{strategy}-{seed}")
        raw = root.with_suffix(".bit").read_bytes()
        parse(raw, design)
        settings(root)
        archived[design,strategy,seed] = raw
    for path in Path("/pads").iterdir():
        pads[path.name] = path.read_bytes()
        parse(pads[path.name], "yadan_blink")
    check(len(pads) == 40, "pad count")
    output["original"] = inventory(archived)
    output["pads"] = inventory(pads)
    by_axis = output["original"]["changes"] = {}
    for axis, name in enumerate(("design","strategy","seed")):
        pairs = [(a, b) for a,b in combinations(archived, 2)
                 if a[:axis]+a[axis+1:] == b[:axis]+b[axis+1:]]
        row = by_axis[name] = dict(pairs=len(pairs))
        values = {key:command_values(raw)[0] for key, raw in archived.items()}
        for register in SLOTS:
            row[register] = sum(values[a][register] != values[b][register] for a,b in pairs)
    output["original"]["default_option_reports"] = 2*len(archived)
    output["pads"]["vs_default"] = {}
    values = {key:command_values(raw)[0] for key,raw in pads.items()}
    for key, names in (("register", [f"c{i:02d}" for i in range(32)]),
                       ("electrical", ["output_pads","both_inputs","alternate","combined"]),
                       ("mixed", ["mixed"]), ("restore", ["restore","undo"])):
        output["pads"]["vs_default"][key] = {
            reg:sum(values[name][reg] != values["default"][reg] for name in names) for reg in SLOTS}


def xor(a, b):
    return bytes(left ^ right for left, right in zip(a, b, strict=True))


def checksum_delta(change, suffix):
    # Leading zero differences leave the XOR of the two accumulators at
    # zero. Count only the changed C1 record and all positions after it.
    data = change + bytes(suffix)
    return crc32(data) ^ crc32(bytes(len(data)))


def header_delta(first, current):
    return tuple(x ^ y for x, y in zip(first, current, strict=True))


def split_before_ec(chunks):
    # Native packets omit the first three TD records and four config
    # commands. They have an independent C1, which precedes F1 in both.
    return chunks[:3] + chunks[4:5] + chunks[-8:]


def same_hardware(root, reference):
    for name in ("layout.json", "circuit.json"):
        check((root/name).read_bytes() == (reference/name).read_bytes(), "hardware changed: "+name)
    receipt = json.loads((root/"report.json").read_bytes())
    previous = json.loads((reference/"report.json").read_bytes())
    check(all(receipt[k] == previous[k] for k in ("pins", "sources", "mapping", "switches", "resources")),
          "prior binding")
    check(receipt["board"] == "not_run" and receipt["timing"] == "not_verified"
          and receipt["implementation"] == "native" and receipt["image_bytes"] == 629447, "delivery")
    return receipt["data_sha256"]


def exercise(output):
    results = output["cases"] = {}
    control = {}
    cases = json.loads(Path("/cases.json").read_bytes())
    for case, (_, _, _, expected) in cases.items():
        reference = Path("/prior", case)
        delivery = Path("/runs", case)
        identity = same_hardware(delivery, reference)
        fragment = (delivery/"image.bit").read_bytes()
        blocks, data, sums = decode(fragment, b"XUMI")
        check(fragment[258:624728] == (reference/"image.bit").read_bytes(), "native EC region")
        raw = Path("/td", case).read_bytes()
        control[case] = raw
        target = parse(raw, "yadan_blink")
        header, _, body = raw.partition(b"\n\n")
        records = unpack(body)
        other_sums = checksums(header)
        check(split_before_ec(blocks) == [records[i] for i in (3,6,7,11)] + records[-8:],
              "known register or tail mismatch")
        if case == "base":
            baseline, previous, original = identity, fragment, data
            origin, old_sums, native_sums = target, other_sums, sums
            predecessor, old_blocks = records, blocks
        check(identity == baseline, "changed device")
        check(records[:8] == predecessor[:8] and records[9:12] == predecessor[9:12] and
              records[-8:] == predecessor[-8:], "other control difference")
        moved = changes(data, original)
        check(len(moved) == expected and moved == changes(target, origin), "payload delta")
        c1 = xor(predecessor[8], records[8])
        td_delta = header_delta(old_sums, other_sums)
        native_delta = header_delta(native_sums, sums)
        adjusted = []
        for i in (0, 1):
            after = sum(len(record)+2*i for record in records[9:])
            adjusted.append(td_delta[i] ^ checksum_delta(c1, after))
        check(tuple(adjusted) == native_delta, "header scope mismatch")
        changed = 0
        for i in range(1259):
            a, b = blocks[6+i], old_blocks[6+i]
            c, d = records[13+i], predecessor[13+i]
            check(xor(a, b) == xor(c, d), "frame difference")
            changed += int(a != b)
        row = results[case] = dict(payload_bits=len(moved), changed_frames=changed, frames=len(data),
                                   changed_user_code=bool(any(c1)), raw_delta_equal=td_delta == native_delta,
                                   corrected_delta_equal=True)
        if case == "restore":
            check(fragment == previous, "restoration")
            row["restored"] = True
    output["vendor"] = inventory(control)
    alternate = Path("/runs/alternate")
    same_hardware(alternate, Path("/prior/base"))
    other = (alternate/"image.bit").read_bytes()
    changed, content, sums = decode(other, b"XUMJ")
    check(content == original and [i for i, (a,b) in enumerate(zip(changed, old_blocks, strict=True))
                                   if a != b] == [3], "user tag altered another block")
    check(all(header_delta(native_sums, sums)), "unchanged header")
    output["alternate"] = dict(different_block=3, changed_checksums=2, payload_bits=0)
    return previous


def mutations(original):
    header, _, body = original.partition(b"\n\n")

    def command(start, value):
        changed = bytearray(body)
        record = body[start+2:start+6] + value.to_bytes(4, "big")
        changed[start+2:start+12] = record+crc16(record).to_bytes(2, "big")
        updated = header
        for key, data in zip(CHECKS, (b"".join(unpack(changed)), changed), strict=True):
            old = field(updated, key)
            updated = updated.replace(old, f"{crc32(data):032b}"[::-1].encode(), 1)
        return updated+b"\n\n"+changed

    def flip(index):
        return original[:index]+bytes([original[index]^1])+original[index+1:]

    yield "register f0", command(0, 0x0a014c35)
    yield "register c7", command(12, (1259 << 16) + 487)
    yield "user code", flip(original.index(field(header,"USER CODE")))
    first = 200+58+6
    yield "bit count 6", flip(first+1)
    payload = original[first+2:first+490]
    yield "CRC 0", original[:first+490]+crc16(payload).to_bytes(2,"big")+original[first+492:]
    yield "bit count 7", original[:first+496]+b"\x00"+original[first+496:-1]
    yield "tail", flip(len(original)-1)
    yield "truncated 1272", original[:-1]
    for key in CHECKS:
        yield key, flip(original.index(field(header, key)))
    a,b = [field(header,key) for key in CHECKS]
    yield "Bitstream CRC", header.replace(a,b"-"*32).replace(b,a).replace(b"-"*32,b)+b"\n\n"+body


def faults(report, original):
    failures = report["faults"] = {}
    for index, (reason, bad) in enumerate(mutations(original)):
        label = f"fault-{index:02d}"
        failures[label] = reject(reason, decode, bad, b"XUMI")
        with Path("/damage", label).open("xb") as out:
            out.write(bad)
    check(decode(original,b"XUMI")[1] == frames(Path("/prior/base/image.bit").read_bytes()), "fault recovery")
    other = Path("/runs/zero/image.bit").read_bytes()
    def prior_expectation():
        check(decode(other, b"XUMI")[1] == frames(Path("/prior/base/image.bit").read_bytes()), "wrong hardware")
    report["wrong_delivery"] = reject("wrong hardware", prior_expectation)


def main():
    report = dict(revision=Path("/revision.txt").read_text().strip(), python=sys.version.split()[0],
                  board="not_run", timing="not_verified", complete_device=False,
                  bytes=629447, body_bytes=629247, packets=1273)
    try:
        original = exercise(report)
        faults(report, original)
        survey(report)
        report["status"] = "ok"
    finally:
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
