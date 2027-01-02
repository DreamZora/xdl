"""Read-only differential check; never export configuration words."""
import json
from pathlib import Path

from audit import checksums, command_values, unpack
from frames import Difference, check, crc16, crc32, parse
from properties import receipt
from readback import reject

# Offsets from the start of the binary section, after each two-byte bit count.
OFFSETS = {0xC2: 56, 0xC3: 68, 0xCA: 116, 0xC4: 128}


def word(op, block):
    label = f"{op:02X}"
    check(len(block) == 10 and block[:4] == bytes([op, 0, 0, 6]), label+".command")
    check(crc16(block[:8]) == int.from_bytes(block[8:], "big"), label+".crc")
    return int.from_bytes(block[4:8], "big")


def compare(op, block, expected):
    diff = word(op, block) ^ expected
    if diff:
        raise Difference(f"{op:02X}.bits:"+",".join(str(i) for i in range(32) if diff >> i & 1))


def faults(body):
    rejected = []
    for op, start in OFFSETS.items():
        block = body[start:start+10]
        expected = word(op, block)
        for i in range(32):
            payload = bytearray(block[:8])
            payload[7-i//8] ^= 1 << (i % 8)
            changed = payload + crc16(payload).to_bytes(2, "big")
            check(word(op, changed) != expected, "mutation")
            rejected.append(reject(f"{op:02X}.bits:{i}", compare, op, changed, expected))
        broken = block[:-1] + bytes([block[-1] ^ 1])
        rejected.append(reject(f"{op:02X}.crc", compare, op, broken, expected))
        if op == 0xC4:
            payload = b"\xc5"+block[1:8]
            wrong = payload + crc16(payload).to_bytes(2, "big")
        elif op in (0xC2, 0xC3):
            other = OFFSETS[op ^ 1]
            wrong = body[other:other+10]
        else:
            wrong = None
        if wrong:
            word(wrong[0], wrong)
            rejected.append(reject(f"{op:02X}.command", compare, op, wrong, expected))
        compare(op, block, expected)
    return rejected


def main():
    base = Path("/version/original")
    receipts = {"version/original": "", "version/va5": "set_param bitgen version 0xA5",
                "pads/pulldown": "set_param bitgen unused_io_status pulldown",
                "on": "set_param bitgen time_info on", "off": "set_param bitgen time_info off",
                "restore": "set_param bitgen time_info on"}
    reference = (base/"td/design.bit").read_bytes()
    parse(reference, "yadan_blink")
    baseline = reference.partition(b"\n\n")[2]
    expected = command_values(reference)[0]
    result = {}
    for name, change in receipts.items():
        root = Path("/")/name
        version = receipt(root, change, base/"td/check.pnl")
        raw = (root/"td/design.bit").read_bytes()
        header, _, body = raw.partition(b"\n\n")
        status = "ok"
        try:
            parse(raw, "yadan_blink")
        except Difference as error:
            check(name == "off" and str(error) == "file.size", name+" "+str(error))
            status = str(error)
        check(checksums(header) == (crc32(b"".join(unpack(body))), crc32(body)), "checksums")
        values, matched, _ = command_values(raw)
        check(matched and values["C1"][0] == version, name+" C1")
        for op, start in OFFSETS.items():
            compare(op, body[start:start+10], int.from_bytes(expected[f"{op:02X}"], "big"))
        control = name in ("version/va5", "pads/pulldown")
        check((values["C1"] != expected["C1"]) == control, name+" control")
        check((body != baseline) == control, name+" body")
        result[name] = dict(header_bytes=len(header), parser=status, body_changed=control)
    print(json.dumps(dict(cases=result, rejected=faults(baseline), board="not_run")))


if __name__ == "__main__":
    main()
