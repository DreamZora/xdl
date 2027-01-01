"""Independent bit-at-a-time readback of the two-scope transport fixture."""
from itertools import product
from pathlib import Path


def check(condition, field):
    if not condition:
        raise ValueError(field)


def crc(data, width, polynomial, state):
    mask = (1 << width) - 1
    for byte in data:
        for index in reversed(range(8)):
            feedback = (state >> (width - 1)) ^ ((byte >> index) & 1)
            state = ((state << 1) & mask) ^ (polynomial if feedback else 0)
    return state


def local(data):
    return crc(data, 16, 0x8005, 0).to_bytes(2, "big")


def whole(data):
    return crc(data, 32, 0x04c11db7, 0xffffffff)


def decode(image, function):
    header, delimiter, body = image.partition(b"\n\n")
    check(delimiter and len(header) == 75, "header")
    blocks = []
    pos = 0
    for bits in (16, 56, 32, 9296):
        check(pos + 2 <= len(body), "missing block")
        check(int.from_bytes(body[pos:pos+2], "big") == bits, "bit length")
        start = pos + 2
        pos = start + bits // 8
        check(pos <= len(body), "truncated block")
        blocks.append(body[start:pos])
    check(pos == len(body), "trailing data")
    command, logic, independent, tail = blocks
    check(command == b"\x53\x13", "command")
    check(logic[1:3] == local(command + logic[:1]), "continued CRC")
    check(logic[3:] == bytes(4), "logic padding")
    check(independent[:2] == b"\xd3\xa5", "second command")
    check(independent[2:] == local(independent[:2]), "reset CRC")
    check(not any(tail), "tail")
    lines = header.split(b"\n")
    for line, prefix, data in zip(lines, (b"lane:", b"wire:"), (b"".join(blocks), body), strict=True):
        text = line.removeprefix(prefix)
        check(len(text) == 32 and not set(text) - {48, 49}, "binary text")
        check(int(text[::-1], 2) == whole(data), prefix.decode())
    check(logic[0] & 0x0f == 0x0e, "switches")
    for a, b in product(range(2), repeat=2):
        q = (logic[0] >> (7 - a - 2*b)) & 1
        check(q == function(a, b), "truth")


def exercise(deliver, original):
    check(local(b"123456789") == b"\xfe\xe8" and whole(b"123456789") == 0x0376e6e7, "CRC controls")
    device = (Path(__file__).resolve().parent / "blocks/device.toml").read_text()
    design = (original / "demo.xum").read_text()
    pins = (original / "pins.json").read_text()

    def emit(name, source=design, part=device, error=None):
        return deliver(name, source="demo.xum", design=source, pins=pins, device=part, error=error)

    image = emit("blocks")
    check(len(image) == 1260, "file length")
    decode(image, int.__xor__)
    edited = emit("blocks-and", design.replace("a ^ b", "a & b"))
    decode(edited, int.__and__)

    def flip(index):
        return image[:index] + bytes([image[index] ^ 1]) + image[index+1:]

    body = 77
    controls = {
        "bit length": flip(body + 5),
        "continued CRC": image[:body+7] + local(image[body+6:body+7]) + image[body+9:],
        "reset CRC": flip(body + 17),
        "missing block": image[:body+19],
        "tail": flip(len(image) - 1),
        "lane:": flip(5),
        "wire:": flip(43),
        # Both CRC scopes and all packet checks remain valid.
        "truth": edited,
    }
    for field, broken in controls.items():
        try:
            decode(broken, int.__xor__)
        except ValueError as exc:
            check(str(exc) == field, f"{field}: wrong rejection: {exc}")
        else:
            raise ValueError(f"undetected: {field}")
    faults = {
        "9296 bits": device.replace("block_length = 2", "block_length = 1"),
        "scan budget": device.replace("zero_pad=1162", "zero_pad=8192"),
        "header": device.replace('"transfer"', '"unknown"'),
    }
    for message, bad in faults.items():
        emit("blocks-retry", part=bad, error=message)
    check(emit("blocks-retry") == image, "transport recovery")
    return {"bytes": len(image), "image_controls": list(controls),
            "device_controls": list(faults), "restored": True}
