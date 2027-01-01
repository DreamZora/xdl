"""Read each protocol block without trusting production frame ranges or counters."""
from itertools import product
from pathlib import Path

from ..transport import check, local

DEVICE = Path(__file__).with_name("device.toml")
COMMAND = bytes.fromhex("ec f0 04 eb")
COUNT = 1259
STEP = 496
MIDDLE = 629


def decode(image, function):
    check(len(image) == 6 + STEP * COUNT, "size")
    check(image[:6] == b"\x00\x20" + COMMAND, "command")
    middle = 6 + MIDDLE * STEP + 2 + 241
    logic = image[middle]
    check(logic & 15 == 14, "switches")
    for a, b in product(range(2), repeat=2):
        check((logic >> (7 - a - 2*b)) & 1 == function(a, b), "truth")
    # Zero runs remain individual frames. Validate every payload and
    # transmitted CRC even when the independently expected CRC repeats.
    zeros = bytes(488)
    empty_crc = local(zeros)
    for i in range(COUNT):
        pos = 6 + i * STEP
        block = image[pos:pos+STEP]
        check(block[:2] == b"\x0f\x70", f"length {i}")
        data = block[2:490]
        check(block[-4:] == bytes(4), f"padding {i}")
        expected = zeros
        if i == 0:
            expected = b"\x80" + zeros[1:]
        elif i == MIDDLE:
            expected = zeros[:241] + bytes([logic]) + zeros[242:]
        elif i == COUNT - 1:
            expected = zeros[:-1] + b"\x01"
        check(data == expected, f"payload {i}")
        crc = empty_crc if data == zeros else local((COMMAND if i == 0 else b"") + data)
        check(block[490:492] == crc, f"crc {i}")
    return dict(logic=f"{logic:02x}", local_crc=image[6 + MIDDLE*STEP + 490:6 + MIDDLE*STEP + 492].hex())


def exercise(deliver, original):
    source = (original / "demo.xum").read_text()
    pins = (original / "pins.json").read_text()
    device = DEVICE.read_text()

    def send(name, part=device, design=source, error=None):
        return deliver("span-" + name, device=part, design=design, source="demo.xum", pins=pins, error=error)

    image = send("first")
    first = decode(image, int.__xor__)
    edited = send("edit", design=source.replace("a ^ b", "a & !b"))
    second = decode(edited, lambda a, b: a & (1 - b))
    start = 6 + MIDDLE * STEP
    offsets = [i for i, (a, b) in enumerate(zip(image, edited, strict=True)) if a != b]
    check(offsets[0] == start+243 and image[offsets[0]] ^ edited[offsets[0]] == 32
          and offsets[1:] and set(offsets[1:]) <= {start+490, start+491}, "unexpected change")

    def flip(pos):
        return image[:pos] + bytes([image[pos] ^ 1]) + image[pos+1:]

    last = len(image) - STEP
    faults = {
        "size": image[:6+STEP] + image[6+2*STEP:],
        "length 629": flip(start+1),
        "crc 0": image[:496] + local(image[8:496]) + image[498:],
        "crc 1258": flip(last+490),
        "padding 1258": flip(last+495),
        "payload 1": image[:6+STEP] + image[last:] + image[6+2*STEP:last] + image[6+STEP:6+2*STEP],
        "truth": edited,
    }
    for reason, bad in faults.items():
        try:
            decode(bad, int.__xor__)
        except ValueError as exc:
            check(str(exc) == reason, f"{reason}: {exc}")
        else:
            raise ValueError(f"undetected: {reason}")

    declarations = {
        "must be positive": device.replace("count=1258", "count=0"),
        "unreferenced configuration bit at 4911232": device.replace("count=1258", "count=1257"),
        "source end": device.replace("count=1258", "count=1259"),
        "stride_btis": device.replace("count=1258", "count=1258,stride_btis=3904"),
        "3952 bits": device.replace("block_length = 2", "block_length = 1"),
        "zero_reset": device.replace("repeat=", "trim=true, repeat="),
    }
    for reason, bad in declarations.items():
        send("retry", part=bad, error=reason)
    check(send("retry") == image, "rollback")
    return dict(main_frames=COUNT, total_bytes=len(image), first=first, edited=second,
                changed_bytes=offsets, rejected=list(faults), declarations=list(declarations), restored=True)
